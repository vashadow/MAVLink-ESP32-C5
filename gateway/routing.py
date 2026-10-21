"""Transparent UDP relay: fixed module peers, per-client reply sockets, optional GCS broadcasts."""
import copy
from datetime import datetime, timezone
import ipaddress
import json
import select
import socket
import threading
from mavlink_identity import Heartbeats

MAX_DATAGRAM = 2048  # Matches the ESP32 UART uplink receive buffer.


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def ipv4(value):
    return str(ipaddress.IPv4Address(value))


def port(value):
    if type(value) is not int or not 1 <= value <= 65535:
        raise ValueError('Routing ports must be integers from 1 to 65535')
    return value


def load_routing(path, devices):
    return parse_routing(json.loads(path.read_text(encoding='utf-8-sig')).get('routing'), devices)


def parse_routing(config, devices):
    if config is None:
        return None
    if not isinstance(config, dict):
        raise ValueError('Invalid routing configuration')
    bind = ipv4(config['bind'])
    known = {d['id']: d for d in devices}
    routes, identities, peers, bindings = [], set(), set(), {(bind, port(config['port']))}
    for raw in config['routes']:
        identity = raw['device_id']
        if identity not in known or identity in identities:
            raise ValueError('Routing IDs must be registered and unique')
        identities.add(identity)
        peer = (known[identity]['host'], port(raw['module_port']))
        if peer in peers:
            raise ValueError('Module peers must be unique')
        peers.add(peer)
        clients, names, destinations = [], set(), set()
        for client in raw['clients']:
            name = client['id']
            if not isinstance(name, str) or not name or name in names:
                raise ValueError('Client IDs must be nonempty and unique per route')
            names.add(name)
            endpoint = (ipv4(client['host']), port(client['port']))
            if endpoint in destinations:
                raise ValueError('Client destinations must be unique per route')
            destinations.add(endpoint)
            reply_port = port(client['reply_port'])
            binding = (bind, reply_port)
            if binding in bindings or endpoint in bindings:
                raise ValueError('Routing sockets and client destinations must not overlap')
            bindings.add(binding)
            access = client.get('access', 'control')
            if access not in ('monitor', 'control'):
                raise ValueError('App access must be monitor or control')
            clients.append({'id': name, 'endpoint': endpoint, 'reply_port': reply_port, 'access':access})
        if not 1 <= len(clients) <= 8:
            raise ValueError('Configure 1-8 clients per module')
        routes.append({'device_id': identity, 'peer': peer, 'clients': clients})
    if not 1 <= len(routes) <= 100:
        raise ValueError('Configure 1-100 routes')
    broadcast = config.get('broadcast')
    if broadcast is not None:
        broadcast = {'bind': ipv4(broadcast['bind']), 'port': port(broadcast['port']),
                     'sources': [(ipv4(s['host']), port(s['port'])) for s in broadcast['sources']]}
        if not broadcast['sources']:
            raise ValueError('Broadcast ingress needs explicit allowed sources')
        if any(broadcast['port'] == p for _, p in bindings):
            raise ValueError('Broadcast ingress must use a separate port')
    # Check all endpoints after every binding is known, preventing relay feedback loops.
    for route in routes:
        for client in route['clients']:
            if client['endpoint'] in bindings or (broadcast and client['endpoint'][1] == broadcast['port']):
                raise ValueError('Client destination overlaps a routing input')
        if route['peer'] in bindings:
            raise ValueError('Module destination overlaps a routing input')
    return {'bind': bind, 'port': config['port'], 'routes': routes, 'broadcast': broadcast}


class UdpRouter:
    def __init__(self, bind, port, routes, broadcast=None):
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.thread = None
        self.sockets = {}
        self.routes = []
        self.module_peers = {}
        self.observers = {}
        self.stats = {'rejected_packets': 0, 'oversized_packets': 0, 'receive_errors': 0,
                      'broadcast_packets': 0, 'broadcast_bytes': 0, 'last_broadcast': None}
        try:
            self.module_socket = self._socket(bind, port)
            self.endpoint = self.module_socket.getsockname()
            self.sockets[self.module_socket] = ('module', None, None)
            for config in routes:
                route = {'device_id': config['device_id'], 'module_endpoint': config['peer'],
                         'downlink_packets': 0, 'downlink_bytes': 0,
                         'uplink_packets': 0, 'uplink_bytes': 0,
                         'last_downlink': None, 'last_uplink': None, 'send_errors': 0, 'clients': []}
                self.routes.append(route)
                self.observers[config['device_id']] = Heartbeats()
                self.module_peers[config['peer']] = route
                for target in config['clients']:
                    sock = self._socket(bind, target['reply_port'])
                    client = {'id': target['id'], 'endpoint': target['endpoint'], 'access':target.get('access','control'),
                              'blocked_packets':0, 'last_attempt':None,
                              'reply_endpoint': sock.getsockname(), 'downlink_packets': 0,
                              'uplink_packets': 0, 'last_downlink': None, 'last_uplink': None,
                              'send_errors': 0}
                    route['clients'].append(client)
                    self.sockets[sock] = ('client', route, client)
            if broadcast:
                sock = self._socket(broadcast['bind'], broadcast['port'])
                self.sockets[sock] = ('broadcast', None, None)
                self.broadcast_endpoint = sock.getsockname()
                self.broadcast_sources = set(broadcast['sources'])
            else:
                self.broadcast_endpoint, self.broadcast_sources = None, set()
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _socket(bind, port):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            if hasattr(socket, 'SIO_UDP_CONNRESET'):
                sock.ioctl(socket.SIO_UDP_CONNRESET, False)
            sock.bind((bind, port))
            sock.setblocking(False)
            return sock
        except BaseException:
            sock.close()
            raise

    def start(self):
        self.thread = threading.Thread(target=self.run, name='mavlink-router', daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=2)
        for sock in self.sockets:
            sock.close()

    def snapshot(self):
        with self.lock:
            for route in self.routes:
                route['mavlink'] = self.observers[route['device_id']].snapshot()
            return copy.deepcopy({'enabled': True, 'listen': self.endpoint,
                                  'broadcast_listen': self.broadcast_endpoint,
                                  'running': bool(self.thread and self.thread.is_alive() and not self.stop.is_set()),
                                  **self.stats, 'routes': self.routes})

    def _uplink(self, data, route, client=None):
        if client is None:
            self.stats['rejected_packets'] += 1
            return
        client['last_attempt'] = timestamp()
        if client['access'] != 'control':
            client['blocked_packets'] += 1
            return
        try:
            self.module_socket.sendto(data, route['module_endpoint'])
        except OSError:
            route['send_errors'] += 1
            if client is not None:
                client['send_errors'] += 1
            return
        route['uplink_packets'] += 1
        route['uplink_bytes'] += len(data)
        route['last_uplink'] = timestamp()
        if client is not None:
            client['uplink_packets'] += 1
            client['last_uplink'] = route['last_uplink']

    def run(self):
        while not self.stop.is_set():
            ready, _, _ = select.select(list(self.sockets), [], [], .2)
            for sock in ready:
                try:
                    data, source = sock.recvfrom(65535)
                except BlockingIOError:
                    continue
                except OSError:
                    with self.lock:
                        self.stats['receive_errors'] += 1
                    continue
                kind, route, client = self.sockets[sock]
                with self.lock:
                    if len(data) > MAX_DATAGRAM:
                        self.stats['oversized_packets'] += 1
                        continue
                    if not data:
                        self.stats['rejected_packets'] += 1
                        continue
                    if kind == 'module':
                        route = self.module_peers.get(source)
                        if route is None:
                            self.stats['rejected_packets'] += 1
                            continue
                        self.observers[route['device_id']].feed(data)
                        route['downlink_packets'] += 1
                        route['downlink_bytes'] += len(data)
                        route['last_downlink'] = timestamp()
                        for output, (category, owner, destination) in self.sockets.items():
                            if category != 'client' or owner is not route:
                                continue
                            try:
                                output.sendto(data, destination['endpoint'])
                                destination['downlink_packets'] += 1
                                destination['last_downlink'] = route['last_downlink']
                            except OSError:
                                destination['send_errors'] += 1
                                route['send_errors'] += 1
                    elif kind == 'client':
                        if source != client['endpoint']:
                            self.stats['rejected_packets'] += 1
                        else:
                            self._uplink(data, route, client)
                    elif source not in self.broadcast_sources:
                        self.stats['rejected_packets'] += 1
                    else:
                        self.stats['broadcast_packets'] += 1
                        self.stats['broadcast_bytes'] += len(data)
                        self.stats['last_broadcast'] = timestamp()
                        for destination in self.routes:
                            sender = next((c for c in destination['clients'] if c['endpoint'] == source or
                                           (source[0] == '127.0.0.1' and c['endpoint'] == (self.endpoint[0], source[1]))), None)
                            self._uplink(data, destination, sender)
