# MAVLink ESP32-C5

Experimental transparent UART/UDP bridge for a Seeed Studio XIAO ESP32-C5,
Pixhawk running Skybrush ArduCopter, and a router-connected ground station.

## Status

### Flight-controller reboot - 0.5.2

Advanced now has a **Reboot flight controller** button separate from the ESP32
restart. It requires a fresh, disarmed ArduPilot/PX4 heartbeat, explicit confirmation,
and an unchanged system ID. Stale, armed, ambiguous and signed links are blocked.
One targeted MAVLink command is sent; it is never automatically retried. Status
shows acknowledgement and confirms reboot only after controller boot time resets
and a new heartbeat arrives. Missing SYSTEM_TIME or an ESP power interruption can
leave the result unconfirmed; check the controller rather than assuming success.

Protocol and UI tests pass. Both ShowDrone1 and ShowDrone2 were updated sequentially
to 0.5.2 on 2026-11-09: valid/confirmed OTA slots, growing UART RX and successful
UDP TX counters, fresh FC heartbeats, and unchanged settings, network policy and
notes. The served page includes the reboot button. Actual FC reboot and cold
power-cycle verification are still pending; no FC reboot command was sent.

### Access-key keyboard shortcut - 0.5.1

Press Enter in the device access-key field to connect. The Connect button remains
available; both use the same connection action. Held Enter and text-composition
events do not submit repeatedly. Installing 0.5.1 is required for this page change.

### Device management features - 0.5.0

The remaining development feature list is implemented:

- Configuration export/import with password-free backups by default, an explicit
  Wi-Fi-password export option, validation preview, and one-blob profile restore.
- A 20-second identify LED action on the device page/API and gateway dashboard.
- Optional backup Wi-Fi, alternating connection attempts while disconnected and
  retaining a healthy backup once connected.
- Opt-in roaming with weak-signal duration, minimum gain, candidate confirmation,
  scan/cooldown limits and failed-target fallback. It defaults to off.
- Named fleet announcements, gateway filtering/review into the inventory editor,
  and a dedicated mDNS service. Enrollment/pairing remains explicit.
- A Notes tab with 16 KiB of UTF-8 text in separate storage, explicit save,
  revision/conflict handling, unsaved-edit warnings and text import/export.

See [device management and API details](docs/device-management.md) and the updated
[TODO list](TODO.md). The 0.5.0 operations manage the ESP; they do not send aircraft
commands. The configuration backup excludes login keys, pairing and notes. The
notes text backup is separate. Original settings stay active until a requested
configuration restart; notes/identify do not restart the device.

Bench validation (2026-11-06): both physical C5s installed and confirmed 0.5.0
sequentially and recovered after software restart. Full-size notes on ShowDrone2
survived save/read, a software restart, another OTA installation and another
restart. Stale note ETags, invalid UTF-8/NUL and oversize saves were rejected.
Original notes were restored after tests. Separate note storage initialized
through OTA without rewriting the installed partition table.

Redacted/private configuration exports, read-only restore previews, invalid
versions/ports/SSID password retention, duplicate/deep JSON, escaped NUL and an
actual profile restore/restart passed. Access keys stayed unchanged. ShowDrone2
also recovered telemetry using a configured backup after an intentionally
unavailable primary; the house router was not disabled. Enabling roaming on a
strong link produced no scans/attempts during a 62-second check. Original primary
Wi-Fi settings, no backup, and roaming off were restored afterward. A final
60-second simultaneous check of both devices passed with increasing UART/UDP
traffic, no resets and no new reported UART/UDP errors.

A temporary non-routing gateway received names from both physical devices.
Filtering and copying a candidate into the review form worked without saving or
applying inventory. Gateway authenticated LED identification reached the selected
device. The real gateway inventory/routing was not started or changed by this
preview. Browser checks covered Notes and Advanced controls; a dependency-free
UI test covers unsaved edits, newline normalization, conflict preservation, UTF-8
byte limits and invalidation of a changed restore file.

All 67 gateway regressions passed on Windows and Linux; portable UTF-8/roaming
policy checks passed with ASan/UBSan. Firmware build and both page-script checks
passed. Application size remains below the existing 2 MiB OTA slots, with about
45% free. Private binaries, credentials and hardware-test logs are not published.

Actual weak-signal AP handover, full router outage, range, cold power cycles,
visual confirmation of the identify pattern and fleet-scale physical stress
remain on the test checklist. Roaming is implemented but is not flight-qualified.

### Diagnostics and link health - 0.4.4

The authenticated device status page/API and gateway now report:

- Reset reason/code, boot count, previous boot's firmware version, running and
  selected slots, exact OTA state, and an explicit `firmware_confirmed` flag.
- The last accepted update target captured at boot. A mismatch is an investigation
  warning, not proof of rollback; external flashing can also cause it.
- Current/minimum free heap, Wi-Fi connection/disconnect events and last reason
  code, UART framing/parity/FIFO/buffer/break/TX errors, UDP receive/send errors,
  oversized/unknown-host drops, and UART chunks dropped with no resolved destination.
- UART byte and UDP packet rates sampled on-device about once per second, plus
  last-activity ages (`-1` means never since boot). Existing gateway poll rates
  remain available for older firmware.

`firmware_state=valid` with `firmware_confirmed=true` establishes explicit OTA
acceptance. Factory, unavailable and undefined states are not labeled confirmed.
The gateway requires explicit validity for new firmware; older devices retain the
legacy check so they can be upgraded. A factory image may start an update but
its resulting OTA image must confirm before the queue advances.

Boot/update history uses a separate versioned NVS journal written only at boot
and accepted updates. It starts with this release and cannot explain earlier
fallbacks retrospectively. Persistence failure is reported without stopping
telemetry. Names, credentials and network settings retain their existing storage.

Counters are since boot and measure transport/driver events, not MAVLink message
loss or radio packet loss. A UART queue can miss events under overload; no RX
flush was added. UDP RX includes rejected datagrams, and TX counts each successful
send, including each destination. Wi-Fi events include failed attempts and
intentional disconnects. No-destination drops can occur during startup while
Wi-Fi/DNS/discovery resolves. Activity ages wrap after about 49.7 days; 32-bit
traffic counters wrap too, while the one-second rates handle counter wrap.

Validation (2026-11-06): the ESP-IDF build and portable rate/counter-wrap test
(ASan/UBSan) passed. All 63 gateway tests passed on Windows and Linux, including
explicit OTA validity, unknown-state queue stopping, field filtering and
fresh-only alerts. Both UI scripts passed syntax checks. The device status page
and a read-only gateway preview displayed the new fields. Real gateway routing
stayed stopped throughout testing.

ShowDrone2 and then ShowDrone1 installed 0.4.4 and reported exact OTA state
`valid`/confirmed. Settings/names were preserved and UART/UDP traffic resumed.
Software restart counters and previous-version history persisted. A second
installation on ShowDrone2 exercised saved update-target matching across a slot
change and another restart. One FIFO overflow was observed on each initial OTA
boot; following software restarts reported zero UART errors and steady polling
showed no new errors. The initial overflow cause has not been established.

The oversized UDP probe did not exercise the application drop counter: fragmented
IPv4 packets are discarded before the socket with this build's reassembly setting.
UART observation is not a controlled fault-injection test. Cold power-cycle,
forced brownout/watchdog and Wi-Fi outage tests remain outstanding. No aircraft
settings or commands were changed.

The backlog, including the future notes page, is in [TODO.md](TODO.md).

### Device names — 0.4.3

Settings now includes a persistent device name, such as `ShowDrone1`. It is shown
in the page heading, browser title, action confirmations and gateway status. The
default uses the complete Wi-Fi MAC (`MAVBridge-<12 hex digits>`). Choose a unique
name of 1–32 ASCII letters, numbers or hyphens, starting with a letter and ending
with a letter or number. The display preserves case; the DHCP/mDNS hostname is
lowercase. This does not change the flight controller's MAVLink system ID.

`http://showdrone1.local/` uses Espressif's mDNS responder and HTTP service
advertisement. It requires multicast reachability; VLANs may need an mDNS
reflector. Duplicate names can be renamed by the responder: the API reports the
active mDNS hostname. DHCP also supplies the requested hostname; home-domain
addresses such as `showdrone1.dm` depend on the router's DNS/DHCP configuration
and are not created by the ESP. The IP address remains a fallback.

API additions:

- `GET /api/identity` is public and returns only `device_name`, `hostname` and
  `mdns_hostname`, allowing the login page to identify its device. It returns no
  credentials or network configuration.
- Authenticated status/settings GETs include those fields too.
- Authenticated `POST /api/name` accepts `{"device_name":"ShowDrone1"}`, saves it
  and reboots only the ESP. Existing `/api/settings` requests remain compatible;
  rename through `/api/name`, not the general settings endpoint.

The name is stored separately in NVS so the existing settings blobs, access key,
pairing and telemetry endpoints are untouched. Older firmware ignores the name;
installing 0.4.3 again restores it. Gateway inventory IDs/labels remain independent;
the dashboard also shows the reported device name and `.local` address. Firmware
updates, naming and network reachability do not establish flight readiness.

Bench validation (2026-11-06): both C5s upgraded sequentially to 0.4.3 and were
named ShowDrone1/ShowDrone2. Authenticated rename, rejection of invalid/unauthorized
names, preservation of all previous settings, OTA confirmation and persistence
after extra software restarts passed. Both `.local` and the test router's `.dm`
names resolved to the expected devices and served the correct public identity.
The gateway's live poll retained both names. UART/UDP forwarding resumed without
reported send errors; two-way traffic was observed on the active second link.
The named heading before login and the Settings name field were checked in the
browser. All 61 gateway tests passed on Windows and Linux; portable name tests
passed with ASan/UBSan, and both web scripts and the browser name pattern passed
syntax/validation checks. A new full power-cycle test after naming has not yet
been performed; the extra restarts above were software restarts.

**Experimental bench firmware; not flight-qualified.** Built with ESP-IDF 6.1.
Pixhawk communication has been verified with Mission Planner and Skybrush.
Version 0.3 adds authenticated Wi-Fi firmware updates and rollback. The partition
table retains NVS and the 2 MiB factory app and adds two 2 MiB OTA slots.
Local sdkconfig contains private bench Wi-Fi settings and must remain ignored.
Defaults select 8 MiB flash and USB Serial/JTAG logging for the XIAO C5.
On-board crystal selection remains ESP-IDF automatic detection (the tested board
reports a 48 MHz crystal). Periodic USB status reports IP, channel, and RSSI.
This application is newly written; no DroneBridge or Skybrush source is bundled.
No project license has been selected yet.

### Bench results — 2026-10-19

- XIAO ESP32-C5HR8 revision 1.0; 8 MiB flash, 48 MHz crystal.
- Pixhawk FMUv3 running Skybrush ArduCopter 4.6.3; TELEM2 MAVLink 2,
  TX/RX/GND only. C5 powered by USB.
- 2.4 GHz: valid system 1/component 1 heartbeats at both 57600 and 115200 UART baud.
- Mission Planner: operator confirmed fresh parameter download with SiK disconnected,
  UDP disconnect/reconnect at 57600, and working connection after changing to 115200.
- Operator confirmed automatic Mission Planner telemetry recovery after C5 reset.
- 5 GHz: connected on channel 64 at approximately -73 dBm; valid downlink heartbeats.
  Operator confirmed Mission Planner parameter refresh on this band.
- Skybrush: discovered vehicle 01 and returned `SYSID_THISMAV = 1` through
  Properties/Messages, confirming a bidirectional parameter transaction.
  GPS/time warnings remain on the indoor bench; show transfer is untested.
- Simultaneous clients on the same PC: Skybrush UDP 14550 and Mission Planner
  UDP 14551. Operator confirmed live telemetry and successful parameter requests
  from both with the C5 on 5 GHz and UART at 115200 baud.
- Version 0.3 on-device OTA checks: unauthorized/invalid/corrupt/truncated and
  interrupted uploads rejected; successful Wi-Fi installation, settings retention,
  continuing UART traffic, reset-triggered rollback and 120-second timeout rollback
  passed. Final installation used the authenticated API. Operator subsequently verified browser file-picker upload, firmware confirmation
  and resumed telemetry in both Mission Planner and Skybrush.
- Wi-Fi outage recovery, range, multi-drone traffic, and flight
  operation have not yet been validated. A C5 reset is not a router-outage test.
- Version 0.2 web checks: authenticated status/configuration, secret redaction,
  invalid-input rejection, changed-port persistence after reboot, and restoration
  all passed on-device. Browser form and live counters inspected.
- Operator verified a changed device password, BOOT-button recovery Wi-Fi login,
  web access, password restoration and telemetry recovery in both ground stations.
  Router-outage recovery remains an outstanding physical bench test.

### Outdoor stationary test - operator report, 2026-10-19

- Drone outside, disarmed, powered by its flight battery; ESP32 powered from the drone
  with USB disconnected.
- Operator reported continuing telemetry in both Mission Planner and Skybrush for at
  least 30 minutes. This was an observation, not an instrumented packet-loss test.
- Skybrush displayed a 3D GPS fix with 13 satellites; the time-sync warning cleared.
- Hardware safety-switch preflight warning remained, as expected for the test setup.
- No flight, range limit, multi-drone load or router-outage recovery was demonstrated.
  Router-outage testing was deferred to avoid disrupting people using the household Wi-Fi.

Implemented: Wi-Fi station mode with DHCP, selectable band, connection retries,
UART1, two fixed UDP destinations, authenticated web configuration, NVS settings,
and a protected recovery access point. MAVLink bytes
are forwarded without parsing or rewriting, including extensions and signatures.
Build-time Wi-Fi settings seed NVS only when no valid saved configuration exists.
They remain embedded in that binary; keep sdkconfig, NVS backups, keys, and binaries private.

Not implemented: dynamic endpoint discovery, MAVLink bridge status messages,
aircraft fleet control, power control, or independent radio failover. UDP is unreliable;
traffic during an outage is not retained. Oversized UDP datagrams can be truncated;
senders must limit datagrams to 2048 bytes. Queue overflow instrumentation and
robustness testing are required before operational use.

## Build

Use ESP-IDF **6.1** with ESP32-C5 support and open its configured shell.
On this machine, load the installer's environment first:

```powershell
. C:\Espressif\tools\Microsoft.v6.1.PowerShell_profile.ps1
$env:PYTHONUTF8 = '1'
```

Then run:

```powershell
idf.py set-target esp32c5
idf.py menuconfig
idf.py build
idf.py -p COM_PORT flash monitor
```

In **MAVLink bridge**, set the router credentials, band, UART baud, and actual GCS
IPv4 addresses or DNS hostnames (firmware 0.4.2+). For numeric destinations, use a DHCP reservation for the GCS. Defaults: bridge receives UDP
14555; primary GCS listens on 14550. Optional secondary receives on 14551, useful
for Mission Planner alongside Skybrush on one computer. Configure each application
accordingly. Incoming traffic is accepted only from configured GCS IPs; this is
not cryptographic authentication. Use a trusted WPA2/WPA3 network.

### DNS destinations (0.4.2)

Both manual destinations accept unicast IPv4 or an ASCII DNS hostname such as
`dragon.dm` (up to 253 characters; labels up to 63). Enter no URL prefix, path or
port in the address field. The JSON API retains the names `primary_ip` and
`secondary_ip` for compatibility, but their values may now be hostnames. Blank
secondary still disables it. DNS requires a valid IPv4/A record reachable through
the DNS server supplied by the router's DHCP; IPv6 and automatic `.local` mDNS
discovery are not part of this change.

Lookups run outside the UART forwarding tasks. Successful lookups refresh roughly
every 60–63 seconds, subject to lwIP's DNS cache TTL; failures retry every 10–13
seconds and pause only that destination. Numeric destinations become available
immediately on Wi-Fi connection. Wi-Fi disconnect clears resolved endpoints and
receive allowlisting; replies from an old connection cannot restore stale endpoints.
After reconnection, names resolve again. The receive allowlist follows the currently
resolved IPv4 addresses. Two destinations resolving to the same IP/port send only
one copy. An authenticated paired gateway still takes priority over manual routing.

Status adds `manual_destinations`, listing each configured host, port, state and
resolved IP. The module webpage displays these independently of gateway discovery.
Hostnames use the same trusted-LAN assumptions as numeric telemetry destinations;
DNS resolution is not authentication.

Saved v1 settings migrate to a separate `settings_v2` NVS key while preserving Wi-Fi,
UART, ports, access key and gateway pairing. The original v1 blob is retained for
rollback. Downgrading to 0.4.1 or earlier uses the last pre-migration settings;
hostname settings and edits saved in 0.4.2 are not understood by old firmware.

Validation on the new C5 covered OTA confirmation, unchanged v1 migration, invalid
host/address rejection, router DNS resolution of `dragon.dm`, a functioning numeric
secondary during primary DNS failure, and receive allowlisting against the resolved
address. Portable C validation tests cover label/name boundaries and malformed IPv4;
the existing 61 gateway tests also passed. This does not establish DNS reliability
under fleet load or a real router record change during flight.

## Browser configuration (0.2)

Open `http://<bridge-IP>/` and enter the device's password (or its initial generated access key).
The key is printed at boot on the physical USB console. Send `key` followed by
Enter at any time to retrieve it again. On this development machine a private
copy may be kept in ignored `build/private-logs/device-access-key.txt`.

The page shows connection/IP/channel/RSSI, UART byte counts, UDP packet counts,
and UDP send errors. Counters reset at boot; send errors may accumulate before
Wi-Fi connects. They are not an end-to-end MAVLink packet-loss measurement.

Edit router SSID/password/band, UART baud, and both ground-station destinations.
A blank password field preserves the existing password. Saving validates and
commits the settings to NVS, then reboots after two seconds. Until reboot the
active transport settings remain unchanged. Firmware updates preserve saved
settings unless NVS is erased; later menuconfig changes do not override them.

The web interface uses HTTP plus a device key, not HTTPS. Use it only on a trusted
local bench network. It is not a flight-control authority or an armed-state
interlock: save only while disarmed, propellers removed. Firmware uploads also require bench-only operation.

### Recovery

If automatic recovery is enabled and the router connection has no IP for 30 seconds,
the bridge stops station mode
and creates a 2.4 GHz access point named `MAVBridge-<MAC suffix>`. It also starts
recovery immediately when no SSID is configured. Hold BOOT (GPIO28) for three
seconds **after normal boot** to force recovery. Holding BOOT through reset enters
the ROM download mode instead. Recovery is indicated by triple LED pulses.

Join that network using the device access key as the Wi-Fi password, then open
`http://192.168.4.1/` and use the same key to configure the router. Recovery does
not erase settings and remains active until reset or a configuration save/reboot.
Telemetry to the normal LAN is unavailable while in recovery mode.

### Live API checks

`tools/check_web.py` uses the Python standard library to test authenticated access,
password redaction, status counters, and invalid-input rejection on an actual bridge.
Add `--exercise-save` only on the bench to temporarily change the receive port,
verify persistence after reboot, and restore the original settings with another reboot:

```powershell
python tools/check_web.py --host <bridge-IP> --key-file <private-key-file> --exercise-save
```

## Bench wiring

The active-low yellow user LED on GPIO27 reports:

- Slow blink (500 ms on/off): waiting for Wi-Fi/IP.
- One short pulse every two seconds: Wi-Fi has an IP address.
- Two short pulses: Wi-Fi ready and UART bytes received since the previous cycle.
- Three short pulses: recovery access point active.

UART activity does not validate MAVLink or prove delivery to a ground station.
The charging LED is controlled separately by the charging circuit.

| XIAO | Flight controller telemetry port |
| --- | --- |
| D6 / GPIO11 TX | RX |
| D7 / GPIO12 RX | TX |
| GND | GND |

Use 3.3 V UART signals. Initially power the XIAO by USB. Verify the exact Pixhawk
connector pinout and power budget before connecting external power. Hardware flow
control is disabled. Set the selected flight controller serial port to MAVLink 2
and the matching baud rate; do not alter unrelated serial ports.

## Acceptance sequence

1. Build and boot with the flight controller disconnected; verify router DHCP.
2. Use a UART loopback or simulator to compare bytes in both directions, including
   fragmented MAVLink 2, custom messages, signed frames, and batched packets.
3. With propellers removed, connect the Pixhawk. Verify Mission Planner parameter
   downloads and Skybrush discovery and show upload/readback separately.
4. Verify Skybrush subnet broadcasts to 14555 and simultaneous GCS destinations.
5. Interrupt Wi-Fi, restart the router, and power-cycle devices in different orders.
6. Measure loss, acknowledgment latency, serial overflow, and upload completion
   with ten simulated vehicles, then ten real bridges, on each band.

## References

- https://wiki.seeedstudio.com/xiao_esp32c5_getting_started/
- https://github.com/DroneBridge/ESP32
- https://github.com/skybrush-io/skybrush-server

Server interoperability must also be checked against the installed Skybrush version.

### Changing the device access key

After connecting to the web UI with the current key, use **Change device access key**.
Enter and confirm a new, case-sensitive password of 8-63 printable ASCII characters. Internal spaces and
punctuation are supported; leading/trailing spaces and non-ASCII characters are rejected
for compatibility with HTTP headers and recovery Wi-Fi. Existing generated keys still work.
Use the Show password buttons to check entered values.
Save it somewhere private first. Applying it restarts the bridge and interrupts telemetry;
perform this only on the bench. The new key becomes both the web access key and recovery
Wi-Fi password after restart. Router credentials and telemetry settings are retained.
The authenticated `POST /api/access-key` endpoint accepts `new_key` and `confirm_key`.
If forgotten, retrieve the active key through the physical USB console using `key`.

### Wi-Fi firmware updates (0.3.0)

Install 0.3.0 once through USB, including the new partition table and rollback-enabled
bootloader. The table retains NVS and the factory app at their existing offsets and adds
two 2 MiB OTA slots plus OTA metadata. Never erase NVS to perform a routine update.
After this migration, log into the web page, select `build/mavlink_esp32_c5.bin` under
**Firmware update over Wi-Fi**, and upload. Use only application binaries built for this
project, ESP32-C5 and this partition layout, with rollback enabled. Do not upload a merged
flash image, bootloader or partition table. OTA cannot update these system partitions.

Only update disarmed on the bench with stable power. Telemetry may pause while flash is
written and disconnects during restart. Keep the authenticated web page open for at least
40 seconds after restart: a successful status request after 30 seconds confirms the new
firmware. Before confirmation, reset/crash rolls back; missing confirmation causes rollback
at 120 seconds. This checks initialization and management access, not flight readiness or
end-to-end MAVLink health. The factory image is the first rollback destination; subsequent
updates alternate OTA slots and retain the last confirmed image. Recovery-mode uploads also
work, but reconnect to the router (or recovery AP) and authenticate within the verification
window after reboot. Retained settings must remain compatible across firmware versions.

`POST /api/firmware` requires `X-Bridge-Key`, `Content-Type: application/octet-stream`,
and a fixed-length application binary body. Size, project identity, ESP chip compatibility
and image integrity are validated before selecting the boot partition. Interrupted or
invalid uploads do not select the candidate image. HTTP/password protection assumes a
trusted LAN; firmware signing and HTTPS are not enabled. Build defaults may embed local
router credentials: do not publish private build binaries or logs. USB remains a physical
recovery path if no working app can boot. Flash firmware only with one power source connected.

Bench OTA regression checks (these restart telemetry):

```powershell
python tools/check_ota.py --host <bridge-IP> --key-file <private-key-file> --image build/mavlink_esp32_c5.bin --exercise-upload --reset-port COM14
# Close all authenticated status pages first; this deliberately withholds confirmation:
python tools/check_ota.py --host <bridge-IP> --key-file <private-key-file> --image build/mavlink_esp32_c5.bin --timeout-only
```

The reset test enters the ROM loader with esptool and restarts from flash; a bare USB
RTS pulse is not a reliable reset on this board. `--rollback-only --reset-port COM14`
repeats just that test. It requires esptool in the selected Python environment.

### Module management UI (0.3.1)

Status, Settings and Advanced tabs separate diagnostics, connection settings and
maintenance. Connection/firmware status and operation messages remain visible across
tabs; status polling and OTA confirmation continue in the background. Advanced includes
password changes, OTA uploads, recovery instructions and **Reboot telemetry module**.
The authenticated, empty-body `POST /api/reboot` restarts only the ESP32 after two seconds;
settings are retained. Use maintenance operations disarmed on the bench. The bridge does
not send aircraft commands. Aircraft testing and control belong in a future gateway.

0.3.1 bench validation: tab selection and arrow-key navigation, authenticated browser
module reboot and automatic reconnection, preserved network settings and UART traffic.

### Automatic recovery policy (0.3.2)

Advanced > Wi-Fi recovery provides `auto_recovery`, a JSON boolean returned by
`GET /api/settings` and `GET /api/status`, and optionally accepted in full settings
updates via `POST /api/settings`. Omission preserves the saved value for older clients;
non-booleans are rejected. Changes apply after restart. The flag uses a separate NVS
key, retaining the original configuration blob and passwords across this upgrade.
The default for new and previously configured devices is **off**.

Off keeps retrying a configured router indefinitely. On is a bench convenience that
switches permanently to the recovery AP after 30 seconds without a router IP; station
retries stop until reboot. Holding BOOT for three seconds always opens recovery, and
an empty configured SSID always opens recovery. These exceptions ignore the flag.
Save changes while disarmed on the bench. Firmware older than 0.3.2 ignores the flag
and always uses automatic 30-second recovery, including after an OTA rollback to it.

0.3.2 on-device checks passed: OTA upgrade preserved existing settings and login,
new policy defaulted off, invalid boolean values were rejected, both flag states
persisted through restart, omission by an older API client preserved the policy,
and the original settings/off policy were restored. Advanced UI and status display
were inspected. A physical router outage/reconnection test remains outstanding.

## Gateway prototype

See [gateway/README.md](gateway/README.md) for the local read-only inventory and status
dashboard and optional two-way UDP MAVLink routing. Monitoring uses the device HTTP
API; routing can be enabled separately without a firmware upgrade. See the gateway
README for per-app reply ports, Skybrush broadcast handling and direct-link fallback.

### Access-point diagnostics (0.3.3)

While connected to a router, `GET /api/status` includes `bssid`, the associated AP radio's
MAC address formatted as uppercase colon-separated hexadecimal. The device Status tab
and gateway dashboard show it alongside signal/channel information. Compare it with your
router/mesh controller's radio BSSIDs to identify the serving node; it may differ from the
node's printed chassis MAC. It is omitted when disconnected or in recovery AP mode.
This diagnostic does not change association, roaming, or band selection. Older firmware
without the field displays an unavailable value in the gateway.

0.3.3 validation: build and JavaScript checks passed; four gateway integration tests
passed including BSSID passthrough. Wi-Fi installation was confirmed on the module,
live authenticated API format checks passed, and both device/gateway displays showed
the same associated AP BSSID. No association or roaming settings were changed.

### Connection-time AP selection (0.3.4)

Station configuration now uses `WIFI_ALL_CHANNEL_SCAN` and
`WIFI_CONNECT_AP_BY_SIGNAL`. At connection time the driver scans all channels in the
configured band and prioritizes matching APs by signal strength rather than stopping
at the first match. Saved SSID, credentials, authentication requirements and band
selection are retained. AP compatibility, availability and connection failures can
still affect which candidate connects; strongest selection is not a roaming guarantee.
Full scans can take longer than fast scans. No periodic scans, forced handoffs or
roaming thresholds are added. Use the displayed BSSID/RSSI to inspect the association.
A connected module remains on its AP until disconnection or restart; reconnect attempts
use this configured policy. Physical comparison with multiple APs remains a field test.

0.3.4 bench validation: build and OTA confirmation passed; saved settings were
unchanged and authenticated API/traffic checks passed. After restart, association
changed from channel 64 at approximately -88 dBm to another AP on channel 161 at
approximately -36 dBm. The gateway reported the new BSSID. This demonstrates improved
selection in this setup, not a complete comparison of every available candidate.

### Gateway two-way routing validation - 2026-10-21

- Enabled the gateway's module listener, separate Skybrush/Mission Planner reply
  sockets and allowlisted Skybrush broadcast ingress. No firmware update was needed.
- Moved the module receive port to 14610, its only telemetry destination to PC:14600,
  and cleared the secondary destination. Original direct-link settings were saved
  privately before the change. Existing Wi-Fi/UART settings were retained.
- Operator confirmed Mission Planner parameter refresh and Skybrush
  `param SYSID_THISMAV` both succeeded through the gateway.
- At that check, the gateway recorded 2,577 module datagrams forwarded to each app,
  207 Mission Planner unicast uplinks, 4 Skybrush unicast uplinks and 396 Skybrush
  broadcasts. No source/size rejects, receive errors or send errors were recorded.
  Counts are socket observations, not packet-loss measurements or delivery guarantees.
- Regression fixtures exercise two simulated module endpoints with two clients,
  byte-preserving forwarding, per-module return isolation, broadcast behavior,
  unknown-source/oversize rejection and occupied-port failure. Actual hardware
  validation remains one module, with no flight/load/redundancy qualification.

### Gateway inventory management - 2026-10-21

The Inventory dashboard now supports add/edit/remove, saved-draft connectivity tests,
per-device ground-station routes, shared listeners and explicit Apply/Discard. New
credentials are versioned private files and are never returned to the browser. Revision
checks protect against stale edits; local session/origin checks protect write endpoints.
Unchanged routes retain their live sockets/counters during Apply. Changed routes may
briefly interrupt telemetry; failures attempt to restore the previous inventory/routes.

Validation covers draft/active isolation, credential retention/redaction, empty inventory,
port conflicts, backup/persistence failures and HTTP write protections. On the live
module, draft save/connectivity/equivalent Apply succeeded with credentials redacted and
routing counters continuing. The browser connectivity and unchanged-save flows passed.
No module settings or firmware were changed; both existing GCS routes remain active.

The final gateway regression suite passed 19 tests, including protection against
browser-supplied credential-file paths. Inventory/draft/key/backup files remain private
and Git-ignored. The active inventory has no pending changes after live verification.

### Gateway sequential firmware updates - 2026-10-21

The Firmware dashboard stages a private application binary and queues selected active
modules one at a time. Each module must reboot into the expected alternate OTA slot,
report the uploaded version, reconnect to its router and clear pending verification
before the next upload begins. Any failure stops the queue; later devices are skipped.
Inventory Apply is blocked during a job. Interrupted jobs never resume automatically.
See [the gateway firmware guide](gateway/README.md#sequential-firmware-updates) for API
and verification limits.

Live validation reinstalled application 0.3.4 through the gateway API on the single
battery-powered C5: ota_0 changed to ota_1, firmware confirmation completed and traffic
resumed with both Skybrush and Mission Planner. Gateway receive/reject/send error
counters were zero at the post-update check. No aircraft commands were sent by the
update service. Two HTTP module simulators verify that device two receives no upload
until device one is confirmed; offline, wrong-version and unconfirmed outcomes stop
later updates. The complete gateway regression suite passed 27 tests.

A follow-up webpage test selected the local application binary with the file chooser,
uploaded it for review, started the selected-device job and displayed its progress.
The operator accepted the native browser confirmation because automation could not
handle that dialog reliably. The job completed with the module online and firmware
confirmed; telemetry routes resumed for both ground stations. This closes the browser
upload/confirmation test gap. Multiple physical modules remain a future hardware test.

### Gateway fleet health and alerts - 2026-10-21

Added a Health & alerts dashboard and `/api/v1/health` with background monitoring of
module reachability, stale status/UART/UDP activity, weak Wi-Fi with hysteresis, repeated
status disconnects, mixed fresh firmware versions and pending firmware confirmation.
App directions display recent/idle traffic independently. Informational alerts never
send aircraft commands. The latest 500 transition/update events persist privately.

Validation: 36 gateway tests passed, including disconnect/recovery deduplication,
120-second disconnect windows, stale readings, counter resets, Wi-Fi thresholds,
firmware comparisons excluding offline data, bounded history/reload and storage failure
retries. JavaScript syntax and tracked-file secret checks passed. Live C5 health showed
one online module, active UART, both ground-station directions recent and no alerts.
No physical disconnection or router outage was induced for this change.

Live disconnect/recovery follow-up (2026-10-21): rebooted only the ESP32 using its
module API. The health page raised an offline alert at 17:22:27 America/New_York,
counted one status disconnect, then recorded recovery and cleared the alert at
17:22:39. The first recovered sample appeared about 19 seconds after the reboot
request. UART activity and both directions of Skybrush/Mission Planner traffic resumed;
gateway receive/reject/send errors remained zero. No router outage or aircraft reboot
was performed. Private screenshots and status samples captured both alert and recovery.

### Gateway MAVLink identification - 2026-10-21

Added passive, CRC-checked MAVLink 1/2 flight-controller heartbeat identification to each
module route. Health now shows system/component ID, vehicle/autopilot type, armed state
and heartbeat age. New warnings cover missing heartbeats, duplicate system IDs across
fresh routes, multiple active IDs on one route and changes from a persisted first-seen
system-ID baseline. Baselines are informational, not hardware identity or authentication.
Signed frames remain unchanged; their signatures are not verified by this observer.

Live validation identified the existing aircraft as system 1/component 1, ArduPilot,
Quadrotor, disarmed with fresh heartbeats, while both GCS routes remained active.
Duplicate and identity-change scenarios were simulated; only one physical aircraft was
available. The 41-test suite covers CRC rejection, split/combined v1/v2 frames, signed
frame preservation, GCS/auxiliary exclusions, stale duplicate clearing, baseline
persistence and module-only observation. No aircraft configuration or commands changed.

### Gateway ground-station access - 2026-10-21

Added per module/app Monitor only and Control allowed policies in the Inventory editor,
with active policy/blocked counters in Monitoring and Health. All monitor uplinks are
blocked, including parameter reads and broadcast ingress; telemetry continues downstream.
Existing clients retain control and new UI app rows default to monitor. Applied access
changes are recorded in the private event history.

Validation: 44 tests passed, covering mixed per-route policies, unicast/broadcast
blocking, denial of unmapped broadcast sources, downlink continuity, persisted drafts,
validation and event logging. Live Mission Planner monitor-only blocked uplink while
telemetry continued and Skybrush retained control. Mission Planner control was then
restored; both transitions were logged. The webpage dropdown saved a monitor-only draft
without changing active control; that test draft was discarded. Both apps finish with
Control allowed and no pending draft. No aircraft commands were generated by the test.

### Isolated multi-drone simulator - 2026-10-21

Added `gateway/simulator.py`: a ten-module loopback lab using temporary configuration,
synthetic MAVLink heartbeats/parameter reads, fake module HTTP status and simplified
OTA responses. The same production gateway components run in a separate instance.
The simulator accepts no real inventory, IP destinations or firmware paths, refuses
real dashboard port 8090 and disables dashboard writes. The healthy demo uses 8091;
its banner clearly identifies simulated devices. Real gateway configuration, device
keys, firmware and network peers are never loaded by the simulator.

All 46 tests passed, including six ten-drone scenarios: unique identities, targeted
routing isolation, monitor-only blocking with downlink, duplicate IDs/expiry, individual
disconnect/recovery and sequential firmware failure stopping later uploads. Tests also
verify loopback bindings, write rejection and temporary-resource cleanup. The demo
showed 10 online devices and zero active alerts. The real gateway was not restarted or
reconfigured for this feature. Simulated behavior does not replace autopilot/hardware,
RF capacity, real OTA image validation or flight testing.

Run `python gateway/simulator.py --count 10 --port 0` for automated checks, or add
`--serve --port 8091` for a healthy dashboard until Ctrl+C. See the gateway guide for
the complete [simulator workflow](gateway/README.md#isolated-multi-drone-simulator).

### Automatic gateway discovery and pairing - 2026-10-21

Firmware 0.4.0 adds opt-in gateway pairing with automatic authenticated endpoint
resolution and unchanged manual destinations as fallback. Unpaired modules announce
on LAN UDP 14620; only a gateway explicitly paired through the authenticated module
API can supply an accepted endpoint. A fresh nonce and HMAC bind the module MAC,
gateway identity, source address and ports. Discovered destinations stay fixed until
Wi-Fi reconnection or reboot. New pairing storage is separate from the original NVS
settings blob. The gateway adds a Discovery page, candidate announcements, persistent
identity/approved mappings and local token-protected pairing APIs.

Live tests covered OTA installation/confirmation, unpaired manual routing, explicit
pairing, authenticated discovery, manual fallback with the listener unavailable,
rejection of invalidly signed replies, and rediscovery when the authentic listener
returned. Gateway identity and approved mapping persisted through gateway restart.
Manual fallback settings and both app control policies remained unchanged. Pairing
status is visible in both web interfaces. Tests use the existing single disarmed drone;
DHCP address changes, VLAN discovery and multiple physical gateways remain untested.
The first release requires module DHCP reservations/current inventory IPs; it does not
implement automatic module-address migration or redundant-gateway failover.

Validation summary: firmware and both web scripts built/checked successfully; all 52
Python gateway tests passed. The final bounded-parser firmware was installed by the
sequential OTA queue, confirmed in its new slot and automatically rediscovered the same
paired gateway without re-enrollment. The real ESP32 rejected two forged HMAC responses
and retained manual fallback, then selected the genuine gateway when its listener
returned. Both app routes resumed with their original control policies and zero gateway
receive/reject/send errors at the final check. No drone commands were issued by these
checks. Module/gateway pairing identities and private logs remain Git-ignored.

### Reliability audit - 2026-10-21

Firmware 0.4.1 and the gateway received a focused reliability pass: startup/shutdown
worker cleanup, cancellation before the next firmware upload, malformed optional
history handling, preservation of damaged pairing identity files for recovery,
bounded HTTP concurrency/timeouts, oversized UDP rejection and discovery reconnect
race protection. Queued status polls stop contacting additional devices on shutdown.
The local gateway regression suite now also runs in GitHub Actions on Windows/Linux.

Local validation passed 60 regression tests, followed by the additional shutdown
poll-queue test and fault suite. ESP-IDF 6.1 built 0.4.1, the gateway installed it
sequentially, and the physical module confirmed its new OTA slot and rediscovered
the same paired gateway. A fragmented oversized UDP probe was discarded by the
network stack (IPv4 reassembly is disabled); it did not exercise the new application
size-check branch. Dashboard JavaScript syntax and tracked-file secret checks passed.
Real multi-drone RF capacity, flight behavior and gateway failover remain unverified.
