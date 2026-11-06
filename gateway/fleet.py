"""ESP32 inventory loading and read-only module polling."""
from concurrent.futures import ThreadPoolExecutor
import copy
from datetime import datetime, timezone
import http.client
import ipaddress
import json
import math
from pathlib import Path
import threading
import time

FIELDS = {'device_name', 'hostname', 'mdns_hostname', 'connected', 'recovery', 'auto_recovery', 'ip', 'channel', 'rssi', 'bssid',
          'uart_rx_bytes', 'uart_tx_bytes', 'udp_rx_packets', 'udp_tx_packets',
          'udp_tx_errors', 'firmware_version', 'firmware_slot',
          'firmware_pending_verify', 'uptime_seconds', 'reboot_pending','local_port','module_mac','discovery_enabled','paired_gateway','destination_source','discovered_gateway_ip','discovered_gateway_port'}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def load_devices(path):
    raw = json.loads(path.read_text(encoding='utf-8-sig'))
    devices, seen = [], set()
    for item in raw['devices']:
        identity = item['id']
        if not isinstance(identity, str) or not identity or identity in seen:
            raise ValueError('Device IDs must be nonempty and unique')
        seen.add(identity)
        host = str(ipaddress.IPv4Address(item['host']))
        port = item.get('port', 80)
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('Invalid device port')
        key_file = (path.parent / item['key_file']).resolve()
        key = key_file.read_text().strip()
        if not 8 <= len(key) <= 63 or any(ord(c) < 32 or ord(c) > 126 for c in key):
            raise ValueError('Invalid device key file')
        label = item.get('name', identity)
        if not isinstance(label, str):
            raise ValueError('Device name must be a string')
        devices.append({'id': identity, 'name': label, 'host': host, 'port': port, '_key': key})
    if not 0 <= len(devices) <= 100:
        raise ValueError('Register 0-100 devices')
    return devices


class Fleet:
    def __init__(self, devices, interval=3, timeout=2, router=None):
        self.devices = devices
        self.router = router
        self.interval, self.timeout = interval, timeout
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.rows = {d['id']: {k: v for k, v in d.items() if not k.startswith('_')} for d in devices}
        for row in self.rows.values():
            row.update(online=False, error='Awaiting first poll', last_seen=None,
                       last_attempt=None, status=None, rates=None, sampled_at=None)

    def poll(self, device):
        # Queued pool work must not contact more modules during shutdown.
        if self.stop.is_set():
            return
        if self.stop.is_set():
            return
        started = time.monotonic()
        status, error = None, None
        conn = http.client.HTTPConnection(device['host'], device['port'], timeout=self.timeout)
        try:
            conn.request('GET', '/api/status', headers={'X-Bridge-Key': device['_key']})
            response = conn.getresponse()
            if response.status != 200:
                error = 'Authentication failed' if response.status == 401 else f'Device HTTP {response.status}'
            else:
                body = response.read(16385)
                if len(body) > 16384:
                    raise ValueError('Response too large')
                raw = json.loads(body, parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("Non-finite number")))
                if not isinstance(raw, dict) or type(raw.get('connected')) is not bool:
                    raise ValueError('Invalid status')
                status = {k: v for k, v in raw.items() if k in FIELDS and type(v) in (str, bool, int, float)
                          and (type(v) is not float or math.isfinite(v))}
        except (OSError, http.client.HTTPException):
            error = 'Device unreachable'
        except (ValueError, TypeError, RecursionError):
            error = 'Invalid device response'
        finally:
            conn.close()
        now = time.monotonic()
        with self.lock:
            row = self.rows[device['id']]
            rates = None
            previous = row['status']
            if status is not None and row['online'] and previous and row['sampled_at'] is not None:
                elapsed = now - row['sampled_at']
                # Counter decreases or uptime reset start a fresh sample (no invented loss/rates).
                if elapsed > 0 and status.get('uptime_seconds', 0) >= previous.get('uptime_seconds', 0):
                    rates = {}
                    for field in ('uart_rx_bytes', 'uart_tx_bytes', 'udp_rx_packets', 'udp_tx_packets'):
                        current, old = status.get(field), previous.get(field)
                        if type(current) is int and type(old) is int and current >= old:
                            rates[field + '_per_second'] = round((current - old) / elapsed, 1)
            row.update(online=status is not None, error=error, last_attempt=utc_now(),
                       latency_ms=round((now - started) * 1000), rates=rates)
            if status is not None:
                row.update(status=status, last_seen=utc_now(), sampled_at=now)

    def snapshot(self):
        with self.lock:
            rows = copy.deepcopy(list(self.rows.values()))
        for row in rows:
            row.pop('sampled_at', None)
        return {'api_version': 1, 'generated_at': utc_now(), 'devices': rows,
                'routing': self.router.snapshot() if self.router else {'enabled': False}}

    def run(self):
        with ThreadPoolExecutor(max_workers=max(1, min(8, len(self.devices)))) as pool:
            while not self.stop.is_set():
                list(pool.map(self.poll, self.devices))
                self.stop.wait(self.interval)

