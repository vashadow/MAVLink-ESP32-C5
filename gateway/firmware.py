"""Private firmware staging and sequential, reboot-confirmed module updates."""
import copy
import hashlib
import http.client
import json
import struct
import threading
import time
import uuid
from fleet import Fleet, load_devices, utc_now

MAX_IMAGE = 2 * 1024 * 1024


def inspect_image(data):
    if not 288 <= len(data) <= MAX_IMAGE or data[0] != 0xe9:
        raise ValueError('Select an ESP32-C5 application .bin (maximum 2 MiB), not a merged flash image.')
    if struct.unpack_from('<H', data, 12)[0] != 0x17 or struct.unpack_from('<I', data, 32)[0] != 0xabcd5432:
        raise ValueError('Image must be an ESP32-C5 application.')
    def field(offset):
        return data[offset:offset+32].split(b'\0', 1)[0].decode('ascii')
    try:
        version, project = field(48), field(80)
    except UnicodeError:
        raise ValueError('Invalid application descriptor.') from None
    if project != 'mavlink_esp32_c5' or not version or any(ord(c) < 32 or ord(c) > 126 for c in version):
        raise ValueError('Image must be a MAVLink ESP32-C5 application with a version.')
    return {'version':version, 'project':project, 'size':len(data), 'sha256':hashlib.sha256(data).hexdigest()}


def firmware_confirmed(status):
    # New devices must report explicit validity. Older devices retain the legacy
    # check so a fleet can migrate without becoming impossible to update.
    if 'firmware_state' in status:
        return status.get('firmware_state') == 'valid' and status.get('firmware_confirmed') is True and status.get('firmware_pending_verify') is False
    return status.get('firmware_pending_verify') is False


class FirmwareUpdates:
    def __init__(self, manager, timeout=100, interval=2):
        self.manager = manager
        self.timeout, self.interval = timeout, interval
        self.image = None
        self.job = None
        self.thread = None
        self.stop = threading.Event()
        self.folder = manager.private / 'firmware'
        self.history = self.folder / 'last-job.json'
        if self.history.exists():
            try:
                self.job = json.loads(self.history.read_text())
                if (not isinstance(self.job,dict) or not isinstance(self.job.get('id'),str)
                        or type(self.job.get('active')) is not bool or not isinstance(self.job.get('devices'),list)
                        or not 1 <= len(self.job['devices']) <= 100
                        or any(not isinstance(r,dict) or not isinstance(r.get('id'),str) or not isinstance(r.get('state'),str) for r in self.job['devices'])):
                    raise ValueError('Invalid saved job')
                if self.job.get('active'):
                    self.job.update(active=False, state='interrupted', message='Gateway restarted. Update outcome is unverified; inspect the device before starting another job.')
                    for row in self.job['devices']:
                        if row['state'] not in ('confirmed', 'failed'):
                            row['state'] = 'unverified'
            except (OSError, ValueError, KeyError, TypeError, RecursionError):
                self.job = None

    @property
    def busy(self):
        return bool(self.job and self.job['active'])

    def snapshot(self):
        with self.manager.lock:
            return copy.deepcopy({'image':self.image, 'job':self.job})

    def stage(self, data):
        from inventory import ConflictError
        metadata = inspect_image(data)
        with self.manager.lock:
            self.manager._require_open()
            if self.busy:
                raise ConflictError('Wait for the current firmware job to finish.')
            self.folder.mkdir(parents=True, exist_ok=True)
            identity = uuid.uuid4().hex
            path = self.folder / (identity + '.bin')
            path.write_bytes(data)
            old = self.image
            self.image = dict(metadata, id=identity)
            if old:
                (self.folder / (old['id'] + '.bin')).unlink(missing_ok=True)
            return self.snapshot()

    def start(self, body):
        from inventory import ConflictError, InventoryError, atomic_json
        with self.manager.lock:
            self.manager._require_open()
            if self.busy:
                raise ConflictError('A firmware job is already running.')
            if not self.image or body.get('image_id') != self.image['id']:
                raise InventoryError('Upload and review the firmware image first.')
            selected = body.get('devices')
            available = {d['id']:d for d in load_devices(self.manager.path)}
            if not isinstance(selected, list) or not selected or any(not isinstance(x,str) for x in selected) or len(set(selected)) != len(selected) or any(x not in available for x in selected):
                raise InventoryError('Select distinct telemetry devices from the active inventory.')
            devices = [available[x] for x in selected]
            image = copy.deepcopy(self.image)
            data = (self.folder / (image['id'] + '.bin')).read_bytes()
            if inspect_image(data)['sha256'] != image['sha256']:
                raise InventoryError('Staged image changed. Upload it again.')
            self.job = {'id':uuid.uuid4().hex, 'active':True, 'state':'running', 'started':utc_now(), 'image':image,
                        'message':'Updates run sequentially; the queue stops on an unverified outcome.',
                        'devices':[{'id':d['id'],'name':d['name'],'state':'queued'} for d in devices]}
            try:
                atomic_json(self.history, self.job)
            except OSError:
                self.job.update(active=False, state='stopped', message='Could not persist the job; no telemetry devices were updated.')
                raise
            self.stop.clear()
            self.thread = threading.Thread(target=self._run, args=(devices,data,image), daemon=True)
            try:
                self.thread.start()
            except RuntimeError:
                self.job.update(active=False, state='stopped', message='Update worker could not start; no telemetry devices were updated.')
                for row in self.job['devices']:
                    row.update(state='skipped', message='Update worker could not start.')
                atomic_json(self.history, self.job)
                raise InventoryError(self.job['message']) from None
            return self.snapshot()

    def _change(self, index=None, **values):
        from inventory import atomic_json
        with self.manager.lock:
            target = self.job if index is None else self.job['devices'][index]
            target.update(values)
            atomic_json(self.history, self.job)

    def _status(self, device):
        fleet = Fleet([device], timeout=2)
        fleet.poll(device)
        row = fleet.snapshot()['devices'][0]
        return row['status'] if row['online'] else None

    def _update(self, index, device, data, image):
        if self.stop.is_set():
            raise ValueError('Gateway stopped. No further uploads will start.')
        self._change(index, state='preflight')
        before = self._status(device)
        slots = {'factory':'ota_0', 'ota_0':'ota_1', 'ota_1':'ota_0'}
        if not before or before.get('connected') is not True or before.get('firmware_slot') not in slots or not (firmware_confirmed(before) or (before.get('firmware_slot') == 'factory' and before.get('firmware_state') == 'factory' and before.get('firmware_pending_verify') is False)) or before.get('reboot_pending') is not False:
            raise ValueError('Telemetry device must be reachable, router-connected and running confirmed firmware before updating.')
        expected = slots[before['firmware_slot']]
        if self.stop.is_set():
            raise ValueError('Gateway stopped. No further uploads will start.')
        self._change(index, state='uploading', previous_slot=before['firmware_slot'], expected_slot=expected)
        conn = http.client.HTTPConnection(device['host'], device['port'], timeout=30)
        try:
            conn.request('POST', '/api/firmware', body=data, headers={'X-Bridge-Key':device['_key'], 'Content-Type':'application/octet-stream'})
            response = conn.getresponse()
            response.read(4096)
            if response.status != 200:
                raise ValueError('Telemetry device rejected the firmware upload. Queue stopped.')
        finally:
            conn.close()
        self._change(index, state='verifying', message='Waiting for new slot, matching version and firmware confirmation after reboot.')
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            if self.stop.wait(self.interval):
                raise ValueError('Gateway stopped. Update outcome is unverified.')
            status = self._status(device)
            if status and status.get('firmware_slot') == expected:
                if status.get('firmware_version') != image['version']:
                    raise ValueError('Unexpected firmware version after reboot. Queue stopped.')
                if status.get('connected') is True and firmware_confirmed(status) and status.get('reboot_pending') is False:
                    self._change(index, state='confirmed', confirmed=utc_now(), version=status['firmware_version'], slot=expected, message='Online in the new slot; firmware confirmed.')
                    return
        raise ValueError('Could not confirm the new firmware before timeout. Queue stopped; check for rollback or an offline device.')

    def _run(self, devices, data, image):
        failed = None
        try:
            for index, device in enumerate(devices):
                failed = index
                self._update(index, device, data, image)
            self._change(state='completed', message='All selected telemetry devices returned online with confirmed firmware.')
        except Exception as error:
            message = str(error) if isinstance(error, ValueError) else 'Update could not be verified. Check device connectivity and gateway storage.'
            # Never expose HTTP response bodies, credentials or file-system errors.
            try:
                if self.job['devices'][failed]['state'] != 'confirmed':
                    self._change(failed, state='failed', message=message)
                for index in range(failed + 1, len(devices)):
                    self._change(index, state='skipped', message='Earlier device was not confirmed.')
                self._change(state='stopped', message=message)
            except OSError:
                with self.manager.lock:
                    self.job.update(state='stopped', message='Job persistence failed. Inspect device; queue stopped.')
        finally:
            with self.manager.lock:
                for row in self.job['devices']:
                    if row['state']=='queued':
                        row.update(state='skipped', message='Queue stopped before this device was updated.')
                self.job['active'] = False
                self.job['finished'] = utc_now()
                try:
                    from inventory import atomic_json
                    atomic_json(self.history, self.job)
                except OSError:
                    pass

    def close(self):
        self.stop.set()
        if self.thread and self.thread.ident is not None:
            self.thread.join(timeout=35)
