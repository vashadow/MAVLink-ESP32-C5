# Gateway prototype

A local device-management dashboard with optional transparent two-way UDP routing.
It polls the existing ESP32 HTTP status API. Without a `routing` configuration, it
does not relay UDP and direct ground-station connections continue unchanged. The
Inventory editor can manage gateway configuration independently.

Dashboard terminology: a **telemetry device** is the ESP32 board and its Wi-Fi,
access key, firmware and gateway inventory ID. A **drone** is the aircraft and its
flight controller, identified from MAVLink heartbeats. Device online status does
not establish drone readiness. Firmware updates and gateway pairing reboot the
telemetry device only; they do not reboot the flight controller. API field names
and saved inventory IDs retain their existing format.

Firmware 0.4.3 reports `device_name`, the DHCP `hostname` and the active
`mdns_hostname` in status. The fleet API retains these fields; dashboard cards
prefer the device-reported name and also show the independently configured
inventory label and `.local` hostname. Older firmware falls back to its inventory
label. Renaming the ESP does not rename its inventory ID or change MAVLink IDs.

Requires Python 3.10+; only the standard library is used.

On Windows, a desktop shortcut can target `pythonw.exe` with the absolute path to
`gateway/launch.pyw` as its quoted argument. It starts the configured gateway in the
background and opens `http://127.0.0.1:8090/`, or opens the existing gateway if it is
already running. Startup failures display a message; diagnostics are saved privately
in `gateway/private/launcher.log`. Closing the browser leaves the gateway running.

1. Copy `inventory.example.json` to `local.inventory.json`.
2. Assign each module a unique inventory ID and its IPv4 address.
3. Put its device password in a private text file and set `key_file` relative to the
   inventory file. `private/` and `local*.json` are ignored by Git. Never commit keys.
4. Run from the repository root:

```powershell
python gateway/server.py --config gateway/local.inventory.json
```

Open http://127.0.0.1:8090. Stop the process with Ctrl+C. Inventory edits use saved drafts and an explicit Apply step; a gateway restart is
not required. Polling runs every three seconds after each batch, with up to eight concurrent
requests and a two-second timeout per device. This is a prototype, not a validated
100-device capacity claim. The dashboard and `GET /api/v1/devices` read cached results
and never return keys. A failed poll marks the last successful sample stale; rates reset
after disconnects, counter decreases and detected module restarts. The monitoring
API is read-only; inventory mutation endpoints require a local session token. The
server binds only to loopback. Mobile/LAN access needs gateway
authentication and transport security before broader exposure.

An inventory ID identifies the registered address, not a verified physical module or
MAVLink system ID. DHCP reservations are useful until permanent identity/discovery is
implemented. No aircraft position, GPS or battery information is collected at this stage.
Status polling also satisfies the module firmware's OTA management-access confirmation;
the gateway does not certify telemetry quality or flight readiness.

Scope: inventory, reachability, last successful poll, firmware/slot/confirmation, Wi-Fi
signal/channel/recovery policy, uptime and bridge counters/rates. No updates, reboot,
module configuration writes, originated aircraft commands, discovery or redundant-gateway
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

Routing is opt-in through the local inventory. Monitoring stays read-only; the Inventory editor changes local gateway configuration.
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

## Inventory management

Use **Inventory** to add, name, edit or remove registered modules, configure their UDP
routes and run **Test connectivity** against a saved draft. Device IDs are stable;
rename the display name instead. To start empty, create `local.inventory.json` containing
`{"devices":[]}` and run the gateway, then add devices through the dashboard.

**Save device draft** and **Save listener draft** persist edits without changing active
polling or routes. A new device requires its current ESP32 access password. Existing
password fields stay blank: blank retains the saved credential. Saving a gateway
password does not change the ESP32 password. Passwords never appear in inventory GET
responses or the UI; newly entered credentials use versioned files in `private/keys/`.
The browser keeps entered values only until save/cancel, not in local storage.

**Apply saved draft** activates the complete saved inventory. The confirmation warns of
possible interruption. Unchanged routing continues using the existing sockets and
counters (including name/password-only inventory edits). Changed routing is validated,
checked for occupied ports, then replaced; brief telemetry interruption is possible.
On failure the manager attempts to restore the previous route and configuration, and
reports a failure if routing could not be restored. Simulated occupied-port, backup and
configuration-write failures are covered by tests. A successful local Apply does not
write ESP32 settings, create firewall rules, reconnect ground-station software, or prove
a new module/GCS endpoint is reachable. Configure those separately before activation.

**Discard draft** returns to active configuration. Revisions reject stale saves/applies
from another browser. Pending drafts survive gateway restart alongside the active
inventory as `local.inventory.draft.json`; restart loads only active configuration.
Private backups of active inventory are kept in `private/backups/`. Backup JSON contains
key-file references, not plaintext passwords. To recover manually, stop the gateway,
copy the chosen backup's contents to the original active inventory file, retain its
original base directory/key files, and restart. Versioned private keys are retained even
after draft discard/device removal so backups remain usable; cleanup is currently manual.
Secrets are not encrypted at rest. Existing external key-file references still work.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/v1/session` | Obtain a local write-session token |
| `GET /api/v1/inventory` | Redacted active/draft inventory, revision and pending state |
| `POST /api/v1/inventory/draft` | Save `{revision, devices, routing}`; optional per-device `password` |
| `POST /api/v1/inventory/test` | Test saved-draft `{id}` through the ESP32 status API |
| `POST /api/v1/inventory/apply` | Activate saved draft with `{revision}` |
| `POST /api/v1/inventory/discard` | Reset draft with `{revision}` |

POST requires `Content-Type: application/json`, a fixed length body and `X-Gateway-Token`
from the current session endpoint. Browser origins must match the local dashboard; Host
must match its loopback address/port. These are CSRF/DNS-rebinding protections, **not**
user authentication or protection against other trusted-computer processes. No CORS is
enabled. Keep this service on loopback until proper gateway authentication/TLS is added.
Connectivity tests, like periodic polling, can confirm a pending module OTA image because
they use its authenticated status endpoint. They do not arm, reboot or configure it.

## Sequential firmware updates

Open **Firmware**, choose `build/mavlink_esp32_c5.bin`, and upload for review.
The gateway checks the application descriptor, C5 chip ID, project and size (2 MiB
maximum). Review its version and SHA-256, select active devices, then start the queue
while the aircraft are on the ground and disarmed. Each module reboots and briefly
interrupts its telemetry; other UDP routes keep running.

The gateway preflights authenticated status, uploads using the saved device key,
and waits up to 100 seconds for the expected alternate OTA slot, uploaded version,
router connection, no pending reboot and `firmware_pending_verify=false`. Its status
polls allow the module to confirm the candidate after 30 seconds. Version plus slot
is the device verification available today; this is not a device-reported SHA-256
comparison or a flight-readiness check. The ESP32 validates the complete image.

Any rejected upload, connection error, wrong version, rollback or confirmation timeout
stops the queue and skips later devices. There is no automatic retry. Check the
failed device before starting another job. Inventory Apply and further uploads are
blocked during the job; inventory draft edits remain available. Gateway restart never
resumes a queue: unfinished entries are marked unverified. A running module may still
confirm through ordinary status polling. Restart verification is a manual check.

Images and the latest job record live under ignored `gateway/private/firmware/`.
They can contain private firmware defaults; do not publish them. A new upload replaces
the previously staged image. Restart requires re-upload before starting a new job.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/v1/firmware` | Staged metadata and latest redacted queue state |
| `POST /api/v1/firmware/image` | Raw application .bin, `application/octet-stream`, fixed length |
| `POST /api/v1/firmware/start` | JSON `{image_id, devices: [active_device_id, ...]}` in queue order |

Both POST endpoints require the same local session token, Host and Origin checks as
inventory writes. Image staging alone never sends firmware to a module. Failed outcomes
are deliberately treated as unverified even if the device may have received the image.

## Fleet health and alerts

The **Health & alerts** tab and read-only `GET /api/v1/health` report link health,
active alerts, fresh firmware-version groups, per-app recent/idle traffic and the latest
500 events (newest first). A background monitor evaluates every 3 seconds even with
no browser open. Events persist under ignored `gateway/private/health-events.json`.
This is private local history; it is not encrypted or an unlimited audit log.

Defaults:

- Module offline: most recent authenticated status poll failed. Authentication errors,
  network failures and invalid responses can all cause this; it is not proof of RF loss.
- Stale status: no fresh successful status within 15 seconds. Startup waits 15 seconds
  for the first sample. Cached readings do not count toward Wi-Fi or firmware checks.
- Stale telemetry: a fresh module's UART RX counter has not advanced for 15 seconds.
  Missing counters mean unknown; a counter reset starts a new baseline.
- Stale route: no module UDP ingress for 15 seconds after a route startup grace period.
- Weak Wi-Fi: RSSI at or below -75 dBm; clears at -70 dBm to avoid threshold chatter.
- Repeated disconnects: at least 3 observed online-to-offline status transitions within
  the last 120 seconds. This window starts fresh after gateway restart.
- Firmware: mixed versions across currently online, fresh devices, or pending module
  firmware confirmation. Different versions are not automatically outdated versions.
- Stopped routing: routing was configured but its worker is no longer running.

Ground-station directions are recent if their gateway timestamps are within 15 seconds,
otherwise idle. Idle uplink can be normal for a quiet app; it does not raise a disconnect
alert. Successful UDP sends show socket activity, not app delivery acknowledgements.
UART bytes do not prove valid MAVLink, GPS quality, aircraft health or flight readiness.

Events record first connections, recoveries, new/cleared alert conditions, reported
firmware-version changes and observed firmware-job state changes. Polling can skip brief
intermediate update states; terminal states from a new completed job are recorded.
An old terminal job is not replayed as a new update on gateway startup. Removal from
inventory retires its alerts without inventing a recovery. Conditions that lose fresh
evidence cease to be active; their history explicitly notes that evidence may be absent.
Expected OTA reboots can generate offline/stale alerts. No alert sends aircraft commands,
reboots a module or changes routing. Thresholds are fixed in this first version.

History write failures leave monitoring active and retry on subsequent evaluations;
the dashboard reports the storage error without exposing private paths or credentials.

## Passive MAVLink drone identification

The health dashboard now separates module availability from flight-controller heartbeat
availability. Each accepted module UDP source has an independent bounded stream observer
for MAVLink 1/2 HEARTBEAT (message 0, CRC extra 50). Split and combined frames are supported.
Only CRC-valid, nonzero system IDs from flight-controller component 1, MAVLink heartbeat
version 3, and non-GCS/non-invalid-autopilot heartbeats create aircraft records. Other
components and all ground-station ingress are excluded. Unknown vehicle/autopilot enums
remain visible numerically. Other MAVLink messages continue through untouched.

Health displays system/component ID, vehicle/autopilot type, armed state and heartbeat
age. A heartbeat is fresh for 5 seconds; older state is explicitly stale. No fresh
heartbeat raises `heartbeat_missing` after the initial grace period even if ESP32 status
remains online. Up to 16 aircraft identities are kept per route. Partial frames reset
after a 5-second ingress gap; UDP loss/reordering can delay parsing until resynchronization.

Fresh heartbeats with the same system ID on different module routes raise an error on
both routes (`duplicate_system_id`). Multiple fresh IDs on one route raise
`multiple_aircraft`. Stale identities do not maintain duplicate warnings. A redundant
link to the same aircraft also produces a duplicate warning: the observer cannot tell
that case from two aircraft with conflicting IDs. Warnings are informational and do
not block, rewrite or reroute commands. Resolve ID conflicts before commanding a fleet.

The first unambiguous observed system ID per inventory device is saved privately in
`gateway/private/drone-identities.json`; later differences raise `identity_changed`.
This baseline survives restarts and is not replaced automatically. It is a learned
reference, not an operator-approved pairing or a unique physical aircraft identifier.
Two aircraft using the same system ID cannot be distinguished by this feature. For an
intentional reassignment, stop the gateway, edit/remove that device's baseline entry in
the private JSON and restart; a pairing editor is future work. Removed inventory IDs
retain their baselines so reusing an ID does not silently discard the reference.

Signed frames pass through byte-for-byte. The observer checks CRC, not cryptographic
signatures, and reports `signature_verified=false`. Identity is telemetry evidence,
not an authentication boundary. The module firmware needs no update for this feature.
Router snapshots expose `routes[].mavlink`; health snapshots include per-device
`aircraft` and `expected_system_id`, plus identity alerts/events.

Protocol references: [packet serialization](https://mavlink.io/en/guide/serialization.html)
and [HEARTBEAT definition](https://mavlink.io/en/messages/common.html#HEARTBEAT).

## Ground-station access management

In Inventory, edit a device and choose **App access** for each ground-station row:

- **Monitor only** (`access: "monitor"`): module telemetry still flows to the app;
  every app-to-module datagram is blocked, including parameter reads, heartbeats,
  signed frames and commands. There is no read-request exception.
- **Control allowed** (`access: "control"`): all app uplink bytes are forwarded unchanged.

Save device draft, then Apply to activate the policy. Drafts alone change no routing.
Apply may briefly restart changed routes; counters reset with router replacement.
Existing configuration rows without `access` retain control for compatibility. New
app rows in the dashboard default to monitor only. The API accepts only these two
values. Access is per module/app route, so an app can control one module and monitor
another. This is not exclusive control ownership or command arbitration.

Both unicast reply sockets and broadcast ingress enforce the route's app policy.
An allowlisted broadcast source must additionally match a registered app endpoint on
that route; unmatched sources no longer fan out. For a specifically allowlisted
127.0.0.1 source, a client on the gateway's bound LAN IP with the same source port is
its local alias and uses the same policy. With a wildcard bind, use exact registered
endpoints. Broadcast allowlisting alone does not grant control. A monitor-only sender
can still broadcast to its separately control-enabled routes.

Monitoring and Health display the active access mode, blocked-packet count and recent
forwarded uplink. Health also shows the last accepted-source uplink attempt (including
blocked attempts). Successful applies record policy additions, changes and removals as
`app_access_changed` events. Blocked packets are counted, not logged individually.

These controls cover gateway paths only. A direct app-to-module connection bypasses
the gateway, and UDP source IP/port identifies an endpoint rather than authenticating
an application process. Keep the module configured to send telemetry only through the
gateway. Monitor-only app heartbeats no longer reach the aircraft; retain an appropriate
control-capable GCS if your aircraft configuration expects them.

## Isolated multi-drone simulator

Run from the repository root with Python 3.11+ (standard library only):

```powershell
python gateway/simulator.py --count 10 --port 0
```

This runs six integration scenarios, prints a JSON pass report and exits nonzero if
an assertion fails. `--port 0` picks an unused loopback dashboard port. To leave a
healthy ten-drone demo running for dashboard inspection instead:

```powershell
python gateway/simulator.py --serve --count 10 --port 8091
```

Open the printed URL, choose Health & alerts, and stop with Ctrl+C. The dashboard is
clearly marked **SIMULATION ONLY** and all write requests are denied. It uses the same
gateway manager, router, health observer and firmware queue as the real gateway.
`--serve` does not inject failures; run the default scenario mode for automated faults.
The supported fleet size is 3-100 (default 10); ten is the validated scenario count.

Isolation is built into the launcher: it accepts no inventory, IP, destination or
firmware-file arguments. It generates temporary inventory/keys, ephemeral UDP app and
module ports, local HTTP module servers, and a separate gateway bound exclusively to
127.0.0.1. Dashboard port 8090 is refused to avoid the real gateway. The simulation
never reads `local.inventory.json`, the real device key or a built firmware binary.
All configuration writes from the demo dashboard are blocked, preventing LAN targets
from being added there. No real service is restarted or reconfigured. Temporary data
and sockets are cleaned up on normal completion or Ctrl+C; forced process termination
can leave a temporary folder for OS/manual cleanup.

Scenario checks:

1. Ten unique flight-controller system IDs with fresh heartbeats.
2. A targeted parameter-read datagram reaches only its intended module.
3. Monitor-only uplink is blocked while telemetry still reaches that app.
4. Duplicate system ID warnings appear on both routes, then clear after expiry.
5. One module disconnects and recovers while the other modules remain online.
6. Device one confirms simulated firmware before device two uploads; device two
   rejects its upload and device three is skipped.

The synthetic HEARTBEAT and parameter-read frames exercise routing, not flight dynamics
or autopilot behavior. Module HTTP status and OTA confirmation use simplified timing.
The descriptor fixture is intentionally **not flashable firmware** and stays in memory;
it is sent only to generated simulated HTTP endpoints. This does not replace hardware,
radio capacity, real flash validation, failsafe or flight testing.

`test_simulator.py` includes the ten-module scenarios in the normal regression suite,
checks loopback binding/read-only UI/port refusal, and verifies cleanup. Existing router
tests additionally cover broadcast access enforcement and byte preservation.

## Automatic gateway discovery and initial pairing (firmware 0.4.0+)

On the real gateway dashboard, open **Gateway discovery** and enable its listener.
New firmware modules announce their MAC, current IP and receive port without disclosing
passwords. Announcements are unverified and never register or pair a module automatically.
For initial setup:

1. Configure module Wi-Fi and retain a working manual destination as fallback.
2. Register its current IP/device access key in Inventory. Enable a UDP route and set
   its module receive port to the port shown in the announcement (14610 on our test module).
3. Save/apply the inventory. The gateway needs a specific LAN IPv4 bind address, not
   0.0.0.0, and a telemetry listener port of at least 1024.
4. With the aircraft on the ground and disarmed, choose **Pair to this gateway**.
   The gateway authenticates to the module using its existing inventory key, records
   the module MAC and writes its gateway ID through `/api/gateway`. The ESP32 reboots.
5. After reconnection, verify **paired_gateway** and the discovered IP/port on this
   page or the module Status tab. Manual IP/port settings are not overwritten.

The module broadcasts a small `MAVGW1` request to UDP 14620 on its local Wi-Fi network.
The gateway uses a persistent random ID from `private/gateway-identity.json`; approved
inventory-device-to-MAC mappings live in `private/gateway-pairings.json`. Keep these
private files, device keys and inventory together when moving/backing up a gateway.
The LAN UDP listener is opt-in; the management webpage remains loopback-only.
To receive IPv4 broadcasts the LAN listener binds 0.0.0.0:14620 and advertises only the
configured routing bind IP. It processes at most 100 requests per second, retains at
most 100 recent candidate announcements, and only answers approved MACs from their
registered inventory IP/receive port, requesting this particular gateway ID.

Responses bind a fresh random nonce, module MAC, gateway ID, source IP, gateway port
and module receive port using HMAC-SHA256 with the device's existing access key.
The module checks the expected gateway ID, nonce, UDP source address/port and HMAC
before using a discovered endpoint. It does not select the first unpaired gateway.
Discovery messages contain no device key. HMAC authenticates discovery; the existing
MAVLink UDP transport itself is still unencrypted and uses host allowlisting.

Routing behavior:

- New firmware defaults to discovery enabled but unpaired; saved manual destinations
  stay active. Unpaired announcements alone cannot redirect telemetry.
- After boot/Wi-Fi reconnection, manual destinations remain active until a matching,
  authenticated gateway response arrives. Retries are jittered (roughly 5-7 seconds
  without an answer); no NVS writes are made for transient discovered IP addresses.
- Once selected, the discovered endpoint replaces both manual destinations for this
  connection. It stays pinned until a Wi-Fi disconnect or ESP32 reboot, preventing
  gateway changes during an otherwise stable link. A gateway process restart at the
  same IP/port is transparent; it does not require pairing again.
- If an already-selected gateway disappears, the module does not switch destinations
  on a heartbeat timer. Manual fallback applies on the next Wi-Fi reconnect/reboot
  while rediscovery is pending. This is not automatic redundant-gateway failover.
- **Unpair and use manual settings** removes pairing and reboots the ESP32 into manual
  routing. The module's Advanced page also provides a local manual-routing restore.
  Disabling just the gateway listener does not reset already selected module endpoints.

This first version still needs module DHCP reservations (or manual inventory host
updates). It discovers the gateway IP/port; it does not automatically migrate module
inventory/routing addresses after module DHCP changes. A gateway LAN-address change
must be configured once on the gateway itself; modules rediscover it after reconnect.
Broadcasts normally stay within one subnet and require permitted LAN UDP traffic;
client isolation/VLAN boundaries can prevent discovery. The manual fallback stays usable.
The simulator does not enable LAN discovery, and its read-only dashboard rejects pairing
and listener changes.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/v1/discovery` | Gateway ID, listener state, approved mappings and unverified recent announcements |
| `POST /api/v1/discovery/enable` | `{enabled: true/false}`; preserve inventory drafts and persist listener mode |
| `POST /api/v1/discovery/pair` | `{id: active_inventory_id}`; authenticated one-time pairing and module reboot |
| `POST /api/v1/discovery/unpair` | `{id: active_inventory_id}`; authenticated manual-routing restore and reboot |

Gateway POST requests use the existing local session token/origin protections. Pairing
is blocked during gateway OTA jobs or a module's pending reboot/firmware confirmation.
The module accepts authenticated `POST /api/gateway` with `{enabled, gateway}` (32 lowercase
hex gateway ID, or empty for unpair), stored in a separate NVS namespace to preserve
settings-blob/rollback compatibility. Status adds `module_mac`, `local_port`,
`discovery_enabled`, `paired_gateway`, `destination_source`, `discovered_gateway_ip`
and `discovered_gateway_port`; no access keys are returned.

### Reliability audit (firmware 0.4.1)

Startup failures now stop previously started workers, and shutdown rejects new
configuration changes and firmware jobs. A sequential update checks for shutdown
again after preflight, before starting an upload. Interrupted jobs remain unverified;
they are never automatically resumed. Invalid optional job/health history is ignored
or filtered. Invalid saved gateway identity or pairing files stop startup without
overwriting them: restore the private backup rather than silently changing trust.

The local HTTP server limits concurrent requests to 16 and applies a five-second
socket inactivity timeout before parsing headers. Excess connections are closed;
deeply nested JSON is rejected. These limits do not replace the loopback binding or
make this a public Internet service.

Firmware 0.4.1 drops oversized incoming UDP datagrams instead of forwarding a
truncated prefix to UART. Discovery replies from a previous Wi-Fi connection cannot
reinstate an endpoint after reconnect. UDP telemetry still requires a trusted LAN.

Run `python -m unittest discover -s gateway -p "test_*.py" -v` for the isolated
gateway/simulator regression suite. GitHub Actions runs it on Windows and Linux;
hardware OTA, radio behavior and the ESP-IDF firmware build require separate checks.
One physical drone has been tested; simulation does not establish real fleet RF
capacity, flight safety or redundant-gateway failover.

## Firmware 0.5.0 device management

Monitoring now shows the active Wi-Fi profile and roaming counters. Registered
online devices reporting management API version 1 have an Identify LED action.
The protected local endpoint is `POST /api/v1/device/identify` with a device `id`;
it uses the stored device key and does not send MAVLink. Firmware jobs block it.

Discovery announcements now include optional device names/hostnames. The discovery
view filters names/MACs/IPs and copies candidates into the inventory editor for
review. It never saves, enrolls, pairs or changes routing automatically. Old
announcements remain accepted; the HMAC endpoint-selection proof is unchanged.
Announcements are unverified hints. Manual IP inventory remains the fallback,
including where broadcast/mDNS cannot cross network boundaries.

Notes, configuration backups/restores and network policy are available through
the device page and its authenticated API. See
[device management](../docs/device-management.md) for storage, credentials,
versioning and validation limits. These features add no Python dependencies.
