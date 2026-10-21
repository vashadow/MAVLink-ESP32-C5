import json
from pathlib import Path
import socket
import tempfile
import time
import unittest
from routing import UdpRouter, load_routing


def udp():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(('127.0.0.1', 0))
    sock.settimeout(1)
    return sock


class RouterTests(unittest.TestCase):
    def setUp(self):
        self.modules, self.clients = [udp(), udp()], [udp(), udp()]
        self.broadcast_sender = udp()
        routes = []
        for index, module in enumerate(self.modules):
            routes.append({'device_id':str(index), 'peer':module.getsockname(),
                           'clients':[{'id':str(n), 'endpoint':s.getsockname(), 'reply_port':0}
                                      for n,s in enumerate(self.clients)]})
        self.router = UdpRouter('127.0.0.1', 0, routes,
                                broadcast={'bind':'127.0.0.1', 'port':0,
                                           'sources':[self.broadcast_sender.getsockname(), self.clients[0].getsockname()]})
        self.router.start()

    def tearDown(self):
        self.router.close()
        for sock in self.modules + self.clients + [self.broadcast_sender]: sock.close()

    def test_byte_preserving_fanout_and_return_isolation(self):
        # Simulates binary/signed payloads and frames split across datagrams: no rewriting.
        payloads = [b'\xfd\x00\xff\x80signed\x00', bytes(range(256)), b'partial-frame-tail']
        reply_addresses = {}
        for index, module in enumerate(self.modules):
            for data in payloads:
                module.sendto(data, self.router.endpoint)
                for n, client in enumerate(self.clients):
                    forwarded, source = client.recvfrom(65535)
                    self.assertEqual(forwarded, data)
                    reply_addresses[index,n] = source
        self.assertNotEqual(reply_addresses[0,0], reply_addresses[1,0])
        for index, module in enumerate(self.modules):
            for n, client in enumerate(self.clients):
                message = b'GCS reply ' + bytes([index,n])
                client.sendto(message, reply_addresses[index,n])
                forwarded, source = module.recvfrom(65535)
                self.assertEqual(forwarded, message)
                self.assertEqual(source, self.router.endpoint)
        for module in self.modules:
            module.settimeout(.05)
            with self.assertRaises(socket.timeout): module.recvfrom(65535)
        snapshot = self.router.snapshot()
        self.assertTrue(all(r['downlink_packets']==3 and r['uplink_packets']==2 for r in snapshot['routes']))

    def test_heartbeat_observed_only_from_module_and_forwarded_unchanged(self):
        from test_identity import heartbeat
        frame=heartbeat(42,v2=True,signed=True)
        self.modules[0].sendto(frame[:8],self.router.endpoint)
        self.modules[0].sendto(frame[8:],self.router.endpoint)
        reply=None
        for client in self.clients:
            first,address=client.recvfrom(65535);second,_=client.recvfrom(65535)
            if client is self.clients[0]:reply=address
            self.assertEqual(first+second,frame)
        rows=self.router.snapshot()['routes'][0]['mavlink']['aircraft']
        self.assertEqual(rows[0]['system_id'],42)
        self.clients[0].sendto(heartbeat(99),reply)
        self.modules[0].recvfrom(65535)
        self.assertEqual([x['system_id'] for x in self.router.snapshot()['routes'][0]['mavlink']['aircraft']],[42])

    def test_monitor_blocks_unicast_and_broadcast_but_keeps_telemetry(self):
        with self.router.lock:
            self.router.routes[0]['clients'][0]['access']='monitor'
        self.modules[0].sendto(b'telemetry',self.router.endpoint)
        received,reply=self.clients[0].recvfrom(65535);self.assertEqual(received,b'telemetry')
        self.clients[1].recvfrom(65535)
        self.clients[0].sendto(b'parameter request',reply)
        self.clients[0].sendto(b'broadcast',self.router.broadcast_endpoint)
        self.assertEqual(self.modules[1].recvfrom(65535)[0],b'broadcast')
        self.modules[0].settimeout(.2)
        with self.assertRaises(socket.timeout):self.modules[0].recvfrom(65535)
        c=self.router.snapshot()['routes'][0]['clients'][0]
        self.assertEqual(c['blocked_packets'],2);self.assertEqual(c['uplink_packets'],0)
        self.assertIsNotNone(c['last_attempt'])
        self.clients[1].sendto(b'allowed',self.router.routes[0]['clients'][1]['reply_endpoint'])
        self.assertEqual(self.modules[0].recvfrom(65535)[0],b'allowed')

    def test_unmapped_allowlisted_broadcast_cannot_bypass_access(self):
        self.broadcast_sender.sendto(b'unmapped',self.router.broadcast_endpoint)
        for module in self.modules:
            module.settimeout(.1)
            with self.assertRaises(socket.timeout):module.recvfrom(65535)
        self.assertGreaterEqual(self.router.snapshot()['rejected_packets'],2)

    def test_allowlisted_broadcast_fanout(self):
        data = b'GCS broadcast'
        self.clients[0].sendto(data, self.router.broadcast_endpoint)
        for module in self.modules:
            self.assertEqual(module.recvfrom(65535)[0], data)
        self.assertEqual(self.router.snapshot()['broadcast_packets'], 1)

    def test_client_broadcast_is_attributed_to_each_route(self):
        self.clients[0].sendto(b'broadcast from app', self.router.broadcast_endpoint)
        for module in self.modules:
            self.assertEqual(module.recvfrom(65535)[0], b'broadcast from app')
        for route in self.router.snapshot()['routes']:
            self.assertEqual(route['clients'][0]['uplink_packets'], 1)
            self.assertEqual(route['clients'][1]['uplink_packets'], 0)
        self.assertTrue(self.router.snapshot()['running'])

    def test_occupied_listener_fails_without_sharing_port(self):
        with self.assertRaises(OSError):
            UdpRouter('127.0.0.1', self.router.endpoint[1], [])

    def test_unknown_sources_and_oversize_are_dropped(self):
        outsider = udp()
        try:
            outsider.sendto(b'unknown module', self.router.endpoint)
            client_socket = self.router.snapshot()['routes'][0]['clients'][0]['reply_endpoint']
            outsider.sendto(b'unknown client', client_socket)
            outsider.sendto(b'unknown broadcast', self.router.broadcast_endpoint)
            self.modules[0].sendto(b'x'*2049, self.router.endpoint)
            deadline = time.monotonic()+2
            while time.monotonic()<deadline:
                j=self.router.snapshot()
                if j['rejected_packets']==3 and j['oversized_packets']==1: break
                time.sleep(.01)
            self.assertEqual(j['rejected_packets'], 3)
            self.assertEqual(j['oversized_packets'], 1)
            for sock in self.modules+self.clients:
                sock.settimeout(.05)
                with self.assertRaises(socket.timeout): sock.recvfrom(65535)
        finally:
            outsider.close()

    def test_routing_config_rejects_duplicate_reply_ports(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'inventory.json'
            config={'routing':{'bind':'127.0.0.1','port':14600,'routes':[
                {'device_id':'one','module_port':14610,'clients':[
                    {'id':'a','host':'127.0.0.1','port':14550,'reply_port':14601},
                    {'id':'b','host':'127.0.0.1','port':14551,'reply_port':14601}]}]}}
            path.write_text(json.dumps(config))
            with self.assertRaises(ValueError): load_routing(path,[{'id':'one','host':'127.0.0.1'}])


if __name__=='__main__': unittest.main()
