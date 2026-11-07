"""Informational link health and bounded, private transition history."""
import copy
from datetime import datetime, timezone
from pathlib import Path
import json
import threading
import time
from fleet import utc_now


class HealthMonitor:
    def __init__(self, folder):
        self.path = Path(folder) / 'health-events.json'
        self.identity_path = Path(folder) / 'drone-identities.json'
        self.baselines = {}
        self.identities_dirty = False
        try:
            saved = json.loads(self.identity_path.read_text())
            if isinstance(saved, dict):
                self.baselines = {k:v for k,v in saved.items() if isinstance(k,str) and type(v) is int and 1 <= v <= 255}
        except (OSError, ValueError):
            pass
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.records, self.active, self.events = {}, {}, []
        self.job_states = {}
        self.persistence_error = None
        self.dirty = False
        self.view = {'devices':[], 'alerts':[], 'firmware_versions':{}, 'summary':{}}
        try:
            saved = json.loads(self.path.read_text())
            if isinstance(saved, list):
                self.events = [e for e in saved[-500:] if isinstance(e,dict)
                               and all(isinstance(e.get(k),str) for k in ('at','kind','message'))
                               and e.get('severity') in ('info','warning','error')
                               and (e.get('device_id') is None or isinstance(e['device_id'],str))]
        except (OSError, ValueError):
            pass
        self._event(None, 'gateway_started', 'info', 'Health monitoring started; connection baselines are being established.')

    def access_changes(self, old, new):
        def policies(config):
            return {(r['device_id'],c['id']):c.get('access','control') for r in (config or {}).get('routes',[]) for c in r['clients']}
        before, after = policies(old), policies(new)
        with self.lock:
            for key in sorted(before.keys() | after.keys()):
                if before.get(key) != after.get(key):
                    self._event(key[0], 'app_access_changed', 'info', key[1] + ': ' + before.get(key,'not configured') + ' -> ' + after.get(key,'removed') + '.')

    def seed_job(self, job):
        if job:
            self.job_states = {(job['id'], row['id']):row['state'] for row in job.get('devices', [])}

    def _event(self, identity, kind, severity, message):
        self.events.append({'at':utc_now(), 'device_id':identity, 'kind':kind, 'severity':severity, 'message':message})
        self.events = self.events[-500:]
        self.dirty = True

    @staticmethod
    def age(stamp):
        try:
            return max(0, (datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds())
        except (ValueError, TypeError):
            return None

    def update(self, fleet, job=None, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            alerts, devices, versions = {}, [], {}
            systems = {}
            routing = fleet.get('routing', {})
            routes = {r['device_id']:r for r in routing.get('routes', [])}
            def alert(identity, kind, severity, message):
                key = (identity, kind)
                alerts[key] = {'device_id':identity, 'kind':kind, 'severity':severity, 'message':message}
            ids = {d['id'] for d in fleet['devices']}
            for identity in list(self.records):
                if identity not in ids:
                    del self.records[identity]
            for device in fleet['devices']:
                identity = device['id']
                rec = self.records.setdefault(identity, {'started':now, 'online':None, 'drops':[], 'rx':None, 'progress':now, 'weak':False})
                attempted = device.get('last_attempt') is not None
                online = bool(device.get('online'))
                age = self.age(device.get('last_seen'))
                fresh = online and age is not None and age <= 15
                if attempted and online != rec['online']:
                    if online:
                        self._event(identity, 'connected' if rec['online'] is None else 'recovered', 'info', 'Authenticated telemetry device status available.')
                    elif rec['online'] is True:
                        rec['drops'].append(now)
                    rec['online'] = online
                rec['drops'] = [t for t in rec['drops'] if now-t <= 120]
                if attempted and not online:
                    alert(identity, 'offline', 'error', 'Telemetry device status unavailable; retained readings are stale. Check power, Wi-Fi and credentials.')
                elif online and not fresh:
                    alert(identity, 'status_stale', 'error', 'Last telemetry device status is older than 15 seconds.')
                elif not attempted and now-rec['started'] >= 15:
                    alert(identity, 'status_stale', 'warning', 'No telemetry device status sample received within 15 seconds.')
                if len(rec['drops']) >= 3:
                    alert(identity, 'repeated_disconnects', 'warning', 'At least 3 status disconnects in 2 minutes.')
                status = device.get('status') or {}
                telemetry = 'unknown'
                if fresh:
                    if status.get('connected') is not True:
                        alert(identity, 'wifi_disconnected', 'warning', 'Telemetry device is reachable but is not connected to its configured router.')
                    rssi = status.get('rssi')
                    if type(rssi) in (int, float) and status.get('connected') is True:
                        rec['weak'] = rssi < -70 if rec['weak'] else rssi <= -75
                        if rec['weak']:
                            alert(identity, 'weak_wifi', 'warning', 'Wi-Fi signal is weak (at or below -75 dBm; clears at -70 dBm).')
                    if status.get('firmware_pending_verify') is True:
                        alert(identity, 'firmware_pending', 'warning', 'Firmware is awaiting post-reboot confirmation.')
                    if status.get('boot_unexpected_image') is True:
                        alert(identity, 'boot_unexpected_image', 'warning', 'Running firmware differs from the last accepted update target; investigate rollback or external flashing.')
                    if status.get('diagnostics_saved') is False:
                        alert(identity, 'diagnostics_unsaved', 'warning', 'Telemetry device could not save boot/update history.')
                    if status.get('firmware_state') in ('unavailable', 'undefined', 'invalid', 'aborted'):
                        alert(identity, 'firmware_state_unknown', 'warning', 'Firmware verification state is unavailable or invalid; inspect before updating.')
                    version = status.get('firmware_version')
                    if isinstance(version, str) and version:
                        versions.setdefault(version, []).append(identity)
                        if rec.get('version') and version != rec['version']:
                            self._event(identity, 'firmware_changed', 'info', 'Reported firmware version changed to ' + version[:32] + '.')
                        rec['version'] = version
                    counter = status.get('uart_rx_bytes')
                    if type(counter) is int:
                        if rec['rx'] is None or counter != rec['rx']:
                            rec['progress'] = now
                        rec['rx'] = counter
                        telemetry = 'active' if now-rec['progress'] < 15 else 'stale'
                        if telemetry == 'stale':
                            alert(identity, 'telemetry_stale', 'warning', 'No new UART bytes from the flight controller for 15 seconds.')
                route = routes.get(identity)
                clients = []
                aircraft = (route or {}).get('mavlink', {}).get('aircraft', [])
                responding = [a for a in aircraft if a['responding']]
                if route and 'mavlink' in route:
                    if not responding and now-rec['started'] >= 5:
                        alert(identity, 'heartbeat_missing', 'warning', 'No fresh flight-controller heartbeat (5 second timeout). Telemetry device connectivity is separate.')
                    if len(responding) > 1:
                        alert(identity, 'multiple_aircraft', 'error', 'Multiple flight-controller system IDs are active on this telemetry device route.')
                    if len(responding) == 1:
                        observed = responding[0]['system_id']
                        if identity not in self.baselines:
                            self.baselines[identity] = observed
                            self.identities_dirty = True
                            self._event(identity, 'drone_identified', 'info', 'First observed flight-controller system ID: ' + str(observed) + '.')
                        elif observed != self.baselines[identity]:
                            alert(identity, 'identity_changed', 'error', 'Observed system ID ' + str(observed) + ' differs from first-observed baseline ' + str(self.baselines[identity]) + '.')
                    for aircraft_item in responding:
                        systems.setdefault(aircraft_item['system_id'], set()).add(identity)
                if route:
                    down_age = self.age(route.get('last_downlink'))
                    if routing.get('running') and now-rec['started'] >= 15 and (down_age is None or down_age > 15):
                        alert(identity, 'route_stale', 'warning', 'Gateway has not received telemetry device UDP traffic for 15 seconds.')
                    for client in route.get('clients', []):
                        da, ua = self.age(client.get('last_downlink')), self.age(client.get('last_uplink'))
                        clients.append({'id':client['id'], 'downlink':'recent' if da is not None and da <= 15 else 'idle',
                                        'uplink':'recent' if ua is not None and ua <= 15 else 'idle',
                                        'access':client.get('access','control'), 'blocked_packets':client.get('blocked_packets',0),
                                        'last_attempt':client.get('last_attempt')})
                devices.append({'id':identity, 'name':status.get('device_name') or device['name'], 'status':'online' if fresh else 'offline' if attempted and not online else 'stale' if attempted else 'waiting',
                                'sample_age_seconds':round(age,1) if age is not None else None, 'telemetry':telemetry, 'disconnects_2min':len(rec['drops']), 'clients':clients, 'aircraft':aircraft, 'expected_system_id':self.baselines.get(identity)})
            for system_id, owners in systems.items():
                if len(owners) > 1:
                    for identity in sorted(owners):
                        alert(identity, 'duplicate_system_id', 'error', 'System ID ' + str(system_id) + ' is active on multiple telemetry device routes: ' + ', '.join(sorted(owners)) + '. Targeted commands may be ambiguous.')
            if routing.get('enabled') and not routing.get('running'):
                alert(None, 'routing_stopped', 'error', 'Configured UDP routing is stopped.')
            if len(versions) > 1:
                alert(None, 'firmware_mixed', 'warning', 'Online telemetry devices report different firmware versions. Review before a fleet update.')
            for key, value in alerts.items():
                if key not in self.active:
                    self._event(value['device_id'], value['kind'], value['severity'], value['message'])
            for key, value in self.active.items():
                if key not in alerts and (value['device_id'] is None or value['device_id'] in ids):
                    self._event(value['device_id'], value['kind'] + '_cleared', 'info', 'No longer active (or fresh evidence unavailable): ' + value['message'])
            self.active = alerts
            if job:
                for row in job.get('devices', []):
                    key = (job['id'], row['id'])
                    state = row['state']
                    old = self.job_states.get(key)
                    # Startup seeds the previous job; a new fast terminal job still gets recorded.
                    if old != state:
                        self._event(row['id'], 'update_' + state, 'error' if state == 'failed' else 'info', 'Firmware update: ' + state + '.')
                    self.job_states[key] = state
                self.job_states = {k:v for k,v in self.job_states.items() if k[0] == job['id']}
            self.view = {'devices':devices, 'alerts':list(alerts.values()), 'firmware_versions':versions,
                         'summary':{'registered':len(devices), 'online':sum(d['status']=='online' for d in devices),
                                    'alerts':len(alerts), 'errors':sum(a['severity']=='error' for a in alerts.values())}}
            if self.dirty or self.identities_dirty:
                try:
                    from inventory import atomic_json
                    if self.identities_dirty:
                        atomic_json(self.identity_path, self.baselines)
                        self.identities_dirty = False
                    atomic_json(self.path, self.events)
                    self.dirty, self.persistence_error = False, None
                except OSError:
                    self.persistence_error = 'Event history could not be saved; current health remains available.'

    def snapshot(self):
        with self.lock:
            return copy.deepcopy(dict(self.view, events=list(reversed(self.events)), persistence_error=self.persistence_error,
                                      thresholds={'status_stale_seconds':15,'telemetry_stale_seconds':15,'weak_wifi_dbm':-75,'wifi_clear_dbm':-70,'disconnects':3,'disconnect_window_seconds':120}))

    def run(self, manager):
        while not self.stop.is_set():
            with manager.lock:
                fleet = manager.fleet.snapshot()
                job = manager.updates.snapshot()['job']
            self.update(fleet, job)
            self.stop.wait(3)
