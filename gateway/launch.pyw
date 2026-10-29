"""Desktop entry point: start the local gateway if needed and open its dashboard."""
import ctypes
import json
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent.parent
URL = 'http://127.0.0.1:8090/'


def available():
    # Ignore system proxy settings for the local service.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(URL + 'api/v1/devices', timeout=1) as response:
            data = json.loads(response.read(2 * 1024 * 1024))
        return data.get('api_version') == 1 and isinstance(data.get('devices'), list) and isinstance(data.get('routing'), dict)
    except (OSError, urllib.error.URLError, ValueError, AttributeError):
        return False


def main():
    if not available():
        config = ROOT / 'gateway' / 'local.inventory.json'
        if not config.is_file():
            raise RuntimeError('Gateway inventory is missing. Configure gateway/local.inventory.json first.')
        folder = ROOT / 'gateway' / 'private'
        folder.mkdir(exist_ok=True)
        log = folder / 'launcher.log'
        with log.open('ab') as output:
            process = subprocess.Popen(
                [sys.executable, '-u', str(ROOT / 'gateway' / 'server.py'), '--config', str(config)],
                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
        deadline = time.monotonic() + 20
        while not available():
            if process.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError('Gateway could not start. Check that UDP ports are available and the inventory is valid.\n\nDetails: ' + str(log))
            time.sleep(.3)
    webbrowser.open(URL)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        if sys.platform == 'win32':
            ctypes.windll.user32.MessageBoxW(None, str(error), 'MAVLink Fleet Gateway', 0x10)
        else:
            raise
