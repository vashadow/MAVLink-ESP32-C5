# Gateway prototype

A local, read-only management gateway. It polls the existing ESP32 HTTP status API;
no module firmware update or telemetry rerouting is required. Mission Planner and
Skybrush keep using their current UDP connections.

Requires Python 3.10+; only the standard library is used.

1. Copy `inventory.example.json` to `local.inventory.json`.
2. Assign each module a unique inventory ID and its IPv4 address.
3. Put its device password in a private text file and set `key_file` relative to the
   inventory file. `private/` and `local*.json` are ignored by Git. Never commit keys.
4. Run from the repository root:

```powershell
python gateway/server.py --config gateway/local.inventory.json
```

Open http://127.0.0.1:8090. Stop the process with Ctrl+C. Inventory changes require a
restart. Polling runs every three seconds after each batch, with up to eight concurrent
requests and a two-second timeout per device. This is a prototype, not a validated
100-device capacity claim. The dashboard and `GET /api/v1/devices` read cached results
and never return keys. A failed poll marks the last successful sample stale; rates reset
after disconnects, counter decreases and detected module restarts. The read-only API
rejects POST, and the server binds only to loopback. Mobile/LAN access needs gateway
authentication and transport security before broader exposure.

An inventory ID identifies the registered address, not a verified physical module or
MAVLink system ID. DHCP reservations are useful until permanent identity/discovery is
implemented. No aircraft position, GPS or battery information is collected at this stage.
Status polling also satisfies the module firmware's OTA management-access confirmation;
the gateway does not certify telemetry quality or flight readiness.

Scope: inventory, reachability, last successful poll, firmware/slot/confirmation, Wi-Fi
signal/channel/recovery policy, uptime and bridge counters/rates. No updates, reboot,
configuration writes, aircraft commands, MAVLink routing, discovery or redundant-gateway
control are implemented yet. Credentials and the inventory remain local files; they are
not encrypted at rest. Operate only on a trusted computer/network.

Run regression checks with:

```powershell
python -m unittest discover -s gateway -p "test_*.py" -v
```

Firmware 0.3.3 adds the connected access point BSSID to the dashboard and cached API.
Older firmware displays `--`; stale/offline cards retain the last known BSSID as stale data.
