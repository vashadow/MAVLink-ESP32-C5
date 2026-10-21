# Gateway prototype

A local device-management dashboard with optional transparent two-way UDP routing.
It polls the existing ESP32 HTTP status API. Without a `routing` configuration, it
remains a read-only monitor and direct ground-station connections continue unchanged.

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
configuration writes, originated aircraft commands, discovery or redundant-gateway
control are implemented yet. Optional routing forwards configured ground stations
in both directions; it does not interpret or originate MAVLink commands. Credentials and the inventory remain local files; they are
not encrypted at rest. Operate only on a trusted computer/network.

Run regression checks with:

```powershell
python -m unittest discover -s gateway -p "test_*.py" -v
```

Firmware 0.3.3 adds the connected access point BSSID to the dashboard and cached API.
Older firmware displays `--`; stale/offline cards retain the last known BSSID as stale data.

## Two-way UDP routing

Routing is opt-in through the local inventory. The HTTP API/dashboard stays read-only.
An example with one module and two apps is in `routing.example.json`. Replace the
example PC/module addresses before enabling it. No firmware upgrade is needed.

Bench port plan (substitute your PC and module addresses):

| Path | Listener/destination |
| --- | --- |
| Module sends to gateway | PC UDP 14600 |
| Gateway sends to module | Module UDP 14610 |
| Skybrush receives telemetry | PC UDP 14550 |
| Skybrush replies to gateway | PC UDP 14601, learned from incoming telemetry |
| Mission Planner receives telemetry | PC UDP 14551 |
| Mission Planner replies to gateway | PC UDP 14602, learned from incoming telemetry |
| Optional Skybrush broadcast ingress | PC UDP 14555; explicit source address/port allowlist |

Start the gateway before modifying the module. In the module Settings page set primary
IP to the PC, primary port 14600, secondary IP blank, and bridge receive port 14610.
This disables duplicate direct telemetry and prevents Skybrush's normal UDP 14555
broadcasts from bypassing the relay. Saving restarts the module. Leave the GCS listening
ports at 14550/14551 and reconnect their sessions after switching if they retain an old
peer. The relay uses one distinct reply socket for each module/client pair, so a reply
received on that socket goes only to its configured module. Clients must send from their
configured receive endpoint. Different source ports need explicit configuration changes;
unknown source endpoints are rejected. Apps that assume a single UDP peer may need
separate connections for multiple modules; only a single real module is validated so far.

Skybrush sends some messages as network broadcasts rather than unicast replies. The
optional broadcast socket forwards packets from its explicitly allowed GCS endpoints to
all configured modules, preserving MAVLink's broadcast behavior. It is not a target-system
router: any targeted MAVLink messages sent to that broadcast ingress also reach every
configured module, whose autopilot applies MAVLink target rules. Unicast reply sockets
stay isolated. Known broadcast senders also count toward their matching client uplink
counters, and broadcasts have separate totals. No packet payloads are logged.

Module source IP **and port** must match inventory. Keep DHCP reservations or update
inventory when addresses change. Do not configure more than one active module with the
same peer endpoint. Data and datagram boundaries are forwarded unchanged; no IDs,
checksums, signatures or timestamps are rewritten. Frames split over UDP datagrams
remain split. Datagrams larger than 2048 bytes are dropped intact to match the ESP32
receive buffer. There is no buffering during outages, retransmission, command arbitration,
MAVLink signing verification, or UDP encryption/authentication. Use only a trusted LAN
and trusted ground-station apps; source allowlists are not cryptographic authentication.
Both apps can send aircraft commands, so coordinate control from their own interfaces.

Routing sockets are exclusively bound (no shared-port taps). One UDP thread processes
bounded datagrams and exposes route/client packet counts, byte totals, last traffic times,
source/size rejects and send errors in `GET /api/v1/devices` under `routing`. They confirm
socket activity, not delivery or command acknowledgement. Polling/health data is separate
from live UDP traffic. Monitor `running` and last-downlink time as well as module HTTP health.

### Direct-link fallback

Stop the gateway's routing process before running another relay on the same ports.
Through the module web UI, restore bridge receive port **14555**, primary PC:**14550**,
and secondary PC:**14551**. Restart/reconnect the two apps as needed. This returns to
our original direct-link bench layout; it does not depend on gateway routing. Keep a
private copy of the previous full settings before a migration. Local bench snapshots
are ignored under `build/private-logs/`; they are not published to GitHub.

Live bench validation on 2026-10-21: one module through the gateway to Mission Planner
and Skybrush; operator confirmed parameter reads in both. Both unicast reply paths
and Skybrush broadcast forwarding were observed without gateway socket errors.
