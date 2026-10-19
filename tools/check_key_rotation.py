"""Bench-only key rotation test: interrupts telemetry twice and restores the original key."""
import argparse
import http.client
import json
from pathlib import Path
import secrets
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', required=True)
    parser.add_argument('--key-file', type=Path, required=True)
    args = parser.parse_args()
    original = args.key_file.read_text().strip()
    parser_key = secrets.token_hex(4)
    trial = "Bench test! " + secrets.token_hex(25) + "X"
    assert len(trial) == 63
    backup = args.key_file.with_name('rotation-trial-key.txt')
    backup.write_text(parser_key + '\n' + trial)  # Physical USB can also retrieve the active key if interrupted.

    def request(token, method='GET', body=None):
        conn = http.client.HTTPConnection(args.host, timeout=5)
        try:
            conn.request(method, '/api/access-key' if method == 'POST' else '/api/settings',
                         json.dumps(body) if body else None,
                         {'X-Bridge-Key': token, 'Content-Type': 'application/json'})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def wait_for(token):
        time.sleep(5)
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            try:
                code, body = request(token)
                if code == 200:
                    return json.loads(body)
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(1)
        raise RuntimeError('Device unavailable; retrieve active key through USB if needed')

    def rotate(current, new):
        code, _ = request(current, 'POST', {'new_key': new, 'confirm_key': new})
        assert code == 200, code
        return wait_for(new)

    code, body = request(original)
    assert code == 200
    config = json.loads(body)
    try:
        assert rotate(original, parser_key) == config
        assert request(original)[0] == 401
        assert rotate(parser_key, trial) == config
        assert request(original)[0] == 401
        print('PASS: new key persisted after restart; old key rejected; settings retained')
    finally:
        # Try the trial key even when the initial response was lost after persistence.
        for candidate in (trial, parser_key):
            code, _ = request(candidate)
            if code == 200:
                assert rotate(candidate, original) == config
                break
        else:
            assert wait_for(original) == config
        assert request(trial)[0] == 401
        backup.unlink()
        print('PASS: original key restored after restart; trial key rejected')


if __name__ == '__main__':
    main()
