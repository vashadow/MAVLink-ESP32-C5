"""Live bench checks. --exercise-save interrupts telemetry twice; never use in flight."""
import argparse
import copy
import http.client
import json
import re
from pathlib import Path
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--key-file", type=Path, required=True)
    parser.add_argument("--exercise-save", action="store_true")
    args = parser.parse_args()
    key = args.key_file.read_text().strip()

    def request(method, path, body=None, token=key):
        conn = http.client.HTTPConnection(args.host, timeout=5)
        headers = {"X-Bridge-Key": token, "Content-Type": "application/json"}
        try:
            conn.request(method, path, json.dumps(body) if body is not None else None, headers)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def get(path):
        code, body = request("GET", path)
        assert code == 200, (path, code)
        return json.loads(body)

    for method, path in [("GET", "/api/settings"), ("GET", "/api/status"), ("POST", "/api/settings"), ("POST", "/api/access-key"), ("POST", "/api/reboot")]:
        assert request(method, path, token="wrong")[0] == 401
    print("PASS: settings, status, and save reject invalid access keys")
    assert request("POST", "/api/reboot", {})[0] == 400
    config = get("/api/settings")
    assert "password" not in config and "access_key" not in config
    assert 8 <= len(key) <= 63
    print("PASS: settings response omits password and access key")
    status = get("/api/status")
    assert status["connected"] and not status["recovery"]
    assert status["auto_recovery"] == config["auto_recovery"]
    assert re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", status["bssid"])
    time.sleep(1)
    assert get("/api/status")["uart_rx_bytes"] > status["uart_rx_bytes"], "No UART traffic"
    print("PASS: connected status and increasing UART receive counter")
    original = {k: v for k, v in config.items() if k != "password_set"}
    original["password"] = ""  # Retain existing secret.
    for field, value in [("band", 3), ("baud", 12345), ("local_port", 80),
                         ("primary_ip", "999.1.2.3"), ("primary_ip", "224.0.0.1"),
                         ("password", "short"), ("ssid", "x" * 33),
                         ("auto_recovery", "false"), ("auto_recovery", 1), ("auto_recovery", None)]:
        invalid = copy.deepcopy(original)
        invalid[field] = value
        assert request("POST", "/api/settings", invalid)[0] == 400, field
    assert get("/api/settings") == config
    print("PASS: invalid settings rejected without changing active settings")
    for body in [{}, {"new_key": "short", "confirm_key": "short"},
                 {"new_key": "g" * 64, "confirm_key": "g" * 64},
                 {"new_key": " leading", "confirm_key": " leading"},
                 {"new_key": "trailing ", "confirm_key": "trailing "},
                 {"new_key": "bad\npassword", "confirm_key": "bad\npassword"},
                 {"new_key": "nonascii\u00e9", "confirm_key": "nonascii\u00e9"},
                 {"new_key": "a" * 32, "confirm_key": "b" * 32},
                 {"new_key": key, "confirm_key": key}]:
        assert request("POST", "/api/access-key", body)[0] == 400
    assert get("/api/settings") == config
    print("PASS: invalid or unchanged replacement keys rejected; current login retained")
    if not args.exercise_save:
        return

    def apply_and_wait(settings):
        assert request("POST", "/api/settings", settings)[0] == 200
        time.sleep(5)
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            try:
                actual = get("/api/settings")
                status = get("/api/status")
                if status["connected"] and not status["reboot_pending"] and all(
                    actual[k] == v for k, v in settings.items() if k != "password"
                ):
                    return
            except (OSError, http.client.HTTPException, AssertionError, ValueError):
                pass
            time.sleep(1)
        raise RuntimeError("Settings did not return after reboot; use recovery mode")

    trial = copy.deepcopy(original)
    trial["local_port"] = 14556 if original["local_port"] != 14556 else 14557
    trial["auto_recovery"] = not original["auto_recovery"]
    try:
        apply_and_wait(trial)
        print("PASS: changed port and recovery option persisted across reboot; access key and Wi-Fi retained")
        legacy = copy.deepcopy(trial)
        del legacy["auto_recovery"]
        apply_and_wait(legacy)
        assert get("/api/settings")["auto_recovery"] == trial["auto_recovery"]
        print("PASS: older-client update without recovery option preserves saved policy")
    finally:
        apply_and_wait(original)
        print("PASS: original settings and recovery policy restored after reboot")


if __name__ == "__main__":
    main()
