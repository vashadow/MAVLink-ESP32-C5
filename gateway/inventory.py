"""Server-owned inventory drafts, private credentials and explicit runtime application."""
import copy
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import threading
import uuid
from fleet import Fleet, load_devices
from routing import UdpRouter, parse_routing, ipv4, port


class ConflictError(ValueError):
    pass


class InventoryError(ValueError):
    pass


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('x', encoding='utf-8') as stream:
            json.dump(value, stream, indent=2, allow_nan=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def revision(config):
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


def public(config):
    return {'devices':[{k: d.get(k, 80 if k == 'port' else d['id'])
                         for k in ('id','name','host','port')} | {'has_key':True}
                        for d in config['devices']],
            'routing':copy.deepcopy(config.get('routing'))}


def normalized_routing(raw, devices):
    parsed = parse_routing(raw, devices)
    if parsed is None:
        return None
    result = {'bind':parsed['bind'], 'port':parsed['port'], 'routes':[]}
    for route in parsed['routes']:
        result['routes'].append({'device_id':route['device_id'], 'module_port':route['peer'][1],
            'clients':[{'id':c['id'],'host':c['endpoint'][0], 'port':c['endpoint'][1],
                        'reply_port':c['reply_port'], 'access':c['access']} for c in route['clients']]})
    if parsed['broadcast']:
        b = parsed['broadcast']
        result['broadcast'] = {'bind':b['bind'],'port':b['port'],
                              'sources':[{'host':h,'port':p} for h,p in b['sources']]}
    return result


class InventoryManager:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.draft_path = self.path.with_name(self.path.stem + '.draft.json')
        self.private = self.path.parent / 'private'
        self.lock = threading.RLock()
        self.active = read_json(self.path)
        devices = load_devices(self.path)
        self.routing_config = parse_routing(self.active.get('routing'), devices)
        self.router = self.fleet = self.worker = None
        self.updates = self.health = self.health_worker = self.discovery = None
        self.last_apply_error = None
        self.closed = False
        try:
            self.router = UdpRouter(**self.routing_config) if self.routing_config else None
            if not self.draft_path.exists():
                atomic_json(self.draft_path, self.active)
            self.fleet, self.worker = self._start_fleet(devices, self.router)
            if self.router:
                self.router.start()
            from firmware import FirmwareUpdates
            from health import HealthMonitor
            from discovery import GatewayDiscovery
            self.updates = FirmwareUpdates(self)
            self.health = HealthMonitor(self.private)
            self.health.seed_job(self.updates.snapshot()['job'])
            self.health_worker = threading.Thread(target=self.health.run, args=(self,), daemon=True)
            self.health_worker.start()
            self.discovery = GatewayDiscovery(self)
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _start_fleet(devices, router):
        fleet = Fleet(devices, router=router)
        worker = threading.Thread(target=fleet.run, daemon=True)
        worker.start()
        return fleet, worker

    def close(self):
        # Signal first and never join a worker while holding the lock it needs.
        with self.lock:
            if self.closed:
                return
            self.closed = True
            if self.health:
                self.health.stop.set()
            if self.fleet:
                self.fleet.stop.set()
            if self.updates:
                self.updates.stop.set()
            if self.discovery:
                self.discovery.stop.set()
        if self.discovery:
            self.discovery.close()
        if self.health_worker and self.health_worker.ident is not None:
            self.health_worker.join(timeout=5)
        if self.updates:
            self.updates.close()
        if self.worker and self.worker.ident is not None:
            self.worker.join(timeout=5)
        if self.router:
            self.router.close()

    def _require_open(self):
        if self.closed:
            raise ConflictError('Gateway is shutting down; no new changes are accepted.')

    def snapshot(self):
        with self.lock:
            return self.fleet.snapshot()

    def inventory(self):
        with self.lock:
            draft = read_json(self.draft_path)
            return {'active':public(self.active), 'draft':public(draft),
                    'revision':revision(draft), 'active_revision':revision(self.active),
                    'pending':draft != self.active, 'last_apply_error':self.last_apply_error}

    def _check_revision(self, expected):
        draft = read_json(self.draft_path)
        if expected != revision(draft):
            raise ConflictError('Inventory changed in another session. Reload before saving or applying.')
        return draft

    def save(self, body):
        with self.lock:
            self._require_open()
            old = self._check_revision(body.get('revision'))
            known = {d['id']:d for d in old['devices']}
            devices, files, seen = [], [], set()
            try:
                items = body['devices']
                if not isinstance(items, list) or len(items) > 100:
                    raise InventoryError('Register at most 100 devices.')
                for d in items:
                    identity, name = d['id'], d['name']
                    if not isinstance(identity, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', identity) or identity in seen:
                        raise InventoryError('IDs must be unique and use 1-64 letters, numbers, underscores or hyphens.')
                    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
                        raise InventoryError('Enter a device name of 1-100 characters.')
                    seen.add(identity)
                    if not isinstance(d['host'], str):
                        raise InventoryError('Enter an IPv4 address.')
                    host, http_port = ipv4(d['host']), port(d.get('port', 80))
                    password = d.get('password', '')
                    if not isinstance(password, str):
                        raise InventoryError('Invalid device password.')
                    if password:
                        if not 8 <= len(password) <= 63 or password != password.strip() or any(not 32 <= ord(c) <= 126 for c in password):
                            raise InventoryError('Use an 8-63 character ASCII password without outer spaces.')
                        relative = 'private/keys/' + uuid.uuid4().hex + '.key'
                        files.append((self.path.parent / relative, password))
                    else:
                        if identity not in known:
                            raise InventoryError('A password is required for a new device.')
                        relative = known[identity]['key_file']
                        saved = (self.path.parent / relative).read_text().strip()
                        if not 8 <= len(saved) <= 63:
                            raise InventoryError('Saved device password is unavailable.')
                    devices.append({'id':identity,'name':name.strip(),'host':host,'port':http_port,'key_file':relative})
                routing = normalized_routing(body.get('routing'), devices)
                candidate = {'devices':devices, 'routing':routing}
                if 'discovery' in self.active: candidate['discovery']=copy.deepcopy(self.active['discovery'])
            except InventoryError:
                raise
            except (ValueError, KeyError, TypeError, OSError):
                raise InventoryError('Invalid inventory or routing. Check IPv4 addresses, IDs and port conflicts.') from None
            # Credentials are versioned private files: changing/discarding a draft cannot
            # overwrite a password still used by active routing or its rollback copy.
            for path, password in files:
                path.parent.mkdir(parents=True, exist_ok=True)
                descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, 'w') as stream:
                    stream.write(password)
            atomic_json(self.draft_path, candidate)
            return self.inventory()

    def discard(self, expected):
        with self.lock:
            self._require_open()
            self._check_revision(expected)
            atomic_json(self.draft_path, self.active)
            return self.inventory()

    def identify(self, identity):
        with self.lock:
            self._require_open()
            if self.updates.busy:raise ConflictError('Wait for firmware updates before identifying a device.')
            device=next((d for d in load_devices(self.path) if d['id']==identity),None)
            if not device:raise InventoryError('Choose an active inventory device.')
            conn=http.client.HTTPConnection(device['host'],device['port'],timeout=3)
            try:
                conn.request('POST','/api/identify',body=b'',headers={'X-Bridge-Key':device['_key']})
                response=conn.getresponse();response.read(1024)
                if response.status!=200:raise InventoryError('Device rejected identification; check firmware and credentials.')
            except (OSError,http.client.HTTPException):
                raise InventoryError('Identification request could not be confirmed.') from None
            finally:conn.close()
            return {'identified':True,'seconds':20,'id':identity}

    def test(self, identity):
        with self.lock:
            self._require_open()
            devices = load_devices(self.draft_path)
            device = next((d for d in devices if d['id'] == identity), None)
            if device is None:
                raise InventoryError('Save the device draft before testing it.')
        fleet = Fleet([device])
        fleet.poll(device)
        return fleet.snapshot()['devices'][0]

    def _preflight(self, desired):
        if not desired:
            return
        owned = {s.getsockname() for s in self.router.sockets} if self.router else set()
        bindings = [(desired['bind'], desired['port'])]
        bindings += [(desired['bind'],c['reply_port']) for r in desired['routes'] for c in r['clients']]
        if desired['broadcast']:
            b = desired['broadcast']
            bindings.append((b['bind'],b['port']))
        probes = []
        try:
            for host, number in bindings:
                if any(number == p and (host == h or host == '0.0.0.0' or h == '0.0.0.0') for h,p in owned):
                    continue
                probes.append(UdpRouter._socket(host, number))
        except OSError:
            raise InventoryError('A requested gateway UDP port is already in use or unavailable. Active routing was kept.') from None
        finally:
            for probe in probes:
                probe.close()

    def apply(self, expected):
        with self.lock:
            self._require_open()
            if self.updates.busy:
                raise ConflictError("Wait for the firmware job before applying inventory changes.")
            draft = self._check_revision(expected)
            if draft == self.active:
                return self.inventory()
            devices = load_devices(self.draft_path)
            desired = parse_routing(draft.get('routing'), devices)
            changed = desired != self.routing_config
            self._preflight(desired) if changed else None
            old_config, old_routing, old_router = self.active, self.routing_config, self.router
            old_fleet, old_worker = self.fleet, self.worker
            new_router = old_router
            old_closed = False
            try:
                # Backups contain file references, never inline device passwords.
                atomic_json(self.private / 'backups' / (uuid.uuid4().hex + '.json'), old_config)
                if changed:
                    if old_router:
                        old_router.close()
                        old_closed = True
                    new_router = UdpRouter(**desired) if desired else None
                    if new_router:
                        new_router.start()
                atomic_json(self.path, draft)
                new_fleet, new_worker = self._start_fleet(devices, new_router)
            except Exception:
                if changed:
                    if new_router and new_router is not old_router:
                        new_router.close()
                    if old_closed:
                        try:
                            old_router = UdpRouter(**old_routing) if old_routing else None
                            if old_router:
                                old_router.start()
                        except OSError:
                            old_router = None
                if read_json(self.path) != old_config:
                    atomic_json(self.path, old_config)
                self.router = old_router
                old_fleet.router = old_router
                self.last_apply_error = 'Apply failed. Previous inventory restored.' if not old_routing or old_router else 'Apply failed; inventory restored but routing could not restart. Check UDP ports.'
                raise InventoryError(self.last_apply_error) from None
            old_fleet.stop.set()
            old_worker.join(timeout=5)
            self.active, self.routing_config, self.router = draft, desired, new_router
            self.fleet, self.worker = new_fleet, new_worker
            self.last_apply_error = None
            self.health.access_changes(old_routing, desired)
            return self.inventory()
