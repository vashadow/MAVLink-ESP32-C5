"""Bench-only OTA checks. Uploads restart telemetry; rollback check resets USB serial."""
import argparse
import http.client
import json
from pathlib import Path
import socket
import subprocess
import sys
import time


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--host', required=True)
    p.add_argument('--key-file', type=Path, required=True)
    p.add_argument('--image', type=Path, required=True)
    p.add_argument('--exercise-upload', action='store_true')
    p.add_argument('--rollback-only', action='store_true', help='Skip negative and normal update checks; test pending reset rollback only')
    p.add_argument('--timeout-only', action='store_true', help='Upload and withhold confirmation to test the 120-second rollback; close authenticated web pages first')
    p.add_argument('--reset-port', help='Also test rollback by resetting pending candidate')
    a = p.parse_args()
    if a.rollback_only and not a.reset_port:
        p.error("--rollback-only requires --reset-port")
    key = a.key_file.read_text().strip()
    image = a.image.read_bytes()

    def request(method, path, body=None, token=key, content_type='application/octet-stream'):
        c = http.client.HTTPConnection(a.host, timeout=90)
        try:
            c.request(method, path, body, {'X-Bridge-Key': token, 'Content-Type': content_type})
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def status():
        code, body = request('GET', '/api/status')
        assert code == 200, code
        return json.loads(body)

    def settings():
        code, body = request('GET', '/api/settings')
        assert code == 200
        return body

    original = status()
    config = settings()
    if a.timeout_only:
        assert not original['firmware_pending_verify']
        assert request('POST', '/api/firmware', image)[0] == 200
        print('Waiting 135 seconds without management requests for automatic rollback', flush=True)
        time.sleep(135)
        restored = status()
        assert restored['firmware_slot'] == original['firmware_slot']
        assert not restored['firmware_pending_verify']
        assert restored['uptime_seconds'] < 40, 'No timeout-triggered restart detected'
        assert settings() == config
        print('PASS: unconfirmed firmware timed out and automatically rolled back; settings retained', flush=True)
        return
    if not a.rollback_only:
        assert request('POST', '/api/firmware', b'x', token='incorrect')[0] == 401
        assert request('POST', '/api/firmware', b'x', content_type='text/plain')[0] == 400
        for body in (b'x', bytes(512), image[:-200], image[:-1] + bytes([image[-1] ^ 1])):
            assert request('POST', '/api/firmware', body)[0] == 400
        # A client disappearing mid-transfer must leave the running app selected.
        with socket.create_connection((a.host, 80), timeout=5) as s:
            s.sendall((f'POST /api/firmware HTTP/1.1\r\nHost: {a.host}\r\n'
                       f'X-Bridge-Key: {key}\r\nContent-Type: application/octet-stream\r\n'
                       f'Content-Length: {len(image)}\r\n\r\n').encode() + image[:8192])
        time.sleep(4)
        assert status()['firmware_slot'] == original['firmware_slot']
        assert settings() == config
        print('PASS: unauthorized, wrong format, corrupt, truncated and interrupted uploads rejected; settings retained', flush=True)
        if not a.exercise_upload:
            return

    def wait(expected_slot=None, confirmed=False):
        deadline = time.monotonic() + 100
        while time.monotonic() < deadline:
            try:
                j = status()
                if (expected_slot is None or j['firmware_slot'] == expected_slot) and (
                    not confirmed or not j['firmware_pending_verify']):
                    return j
            except (OSError, http.client.HTTPException, ValueError):
                pass
            time.sleep(2)
        raise RuntimeError('Firmware did not return in expected state')

    installed = original
    if not a.rollback_only:
        assert request('POST', '/api/firmware', image)[0] == 200
        time.sleep(6)
        installed = wait(confirmed=True)
        assert installed['firmware_slot'] != original['firmware_slot']
        assert settings() == config
        before = installed['uart_rx_bytes']
        time.sleep(2)
        assert status()['uart_rx_bytes'] > before
        print('PASS: Wi-Fi upload booted another slot, confirmed after health window; settings and UART traffic retained', flush=True)
    if a.reset_port:
        assert request('POST', '/api/firmware', image)[0] == 200
        time.sleep(7)
        candidate = status()
        assert candidate['firmware_pending_verify']
        assert candidate['firmware_slot'] != installed['firmware_slot']
        subprocess.run([sys.executable, '-m', 'esptool', '--chip', 'esp32c5',
                        '--port', a.reset_port, 'run'], check=True, capture_output=True)
        time.sleep(6)
        restored = wait(installed['firmware_slot'], confirmed=True)
        assert settings() == config
        print('PASS: reset of unconfirmed firmware rolled back to previous confirmed slot', flush=True)


if __name__ == '__main__':
    main()
