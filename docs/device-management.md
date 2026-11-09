# Device management API (firmware 0.5.2)

All endpoints below require the existing `X-Bridge-Key` header. They manage the
ESP32 telemetry device, except the explicit flight-controller reboot below. Status reports
`management_api_version: 1`. The public `/api/identity` response stays limited to
device names. Existing settings/firmware/pairing endpoints remain available.

## Notes

- `GET /api/notes`: UTF-8 plain text, with `ETag: "<revision>"` and
  `X-Notes-Max-Bytes: 16384`. An empty store returns empty text and revision zero.
- `POST /api/notes`: send the text with exact content type
  `text/plain; charset=utf-8` and `If-Match` equal to the last ETag. Empty text
  clears notes. A successful save returns a new ETag, without rebooting.
- Stale revisions return 409 and retain saved notes. Invalid UTF-8, NUL, most
  ASCII control characters, missing revision or more than 16384 bytes return 400.
  Read errors are reported; corrupt stores are not automatically erased.

The Notes tab loads text on demand, counts UTF-8 bytes, warns about unsaved edits,
shows loaded/saved revisions, and imports/exports text files. Import fills the
editor; Save is a separate action. Tabs retain unsaved text. Navigation/restart
warnings do not replace saving or downloading it. Revisions identify saves, not
wall-clock timestamps; the displayed save time is the browser's local time.

Notes use their own 128 KiB NVS region at `0x612000`, after existing OTA data.
The stored text is limited to 16 KiB to leave room for transactional rewrites and
garbage collection. It does not occupy the original 24 KiB configuration store
or reduce either 2 MiB OTA slot. New USB installs declare the partition in CSV;
OTA upgrades register the same region at runtime only if flash-size and overlap
checks succeed. Conflicting layouts disable notes rather than overwriting them.
Older firmware ignores this area. Full-chip erasure destroys notes; keep backups.

Only a requested note read/write allocates the text buffer; there is no permanent
16 KiB RAM buffer. NVS itself has a small metadata/cache cost. Flash writes can
briefly delay telemetry, so edit/save maintenance notes on the ground.

## Identify LED

`POST /api/identify` with an empty body blinks the board LED rapidly for 20 seconds.
It does not reboot, alter routing or send MAVLink. Normal status pulses resume
afterward. Status reports `identify_active`. The gateway also exposes this through
its local protected `POST /api/v1/device/identify` with `{"id":"inventory-id"}`.
The gateway requires an active registered device and rejects requests during a
firmware job. This is disabled on the isolated simulator dashboard.

## Network policy

`GET /api/network-policy` returns:

```json
{
  "backup_ssid": "",
  "backup_band": 0,
  "backup_password_set": false,
  "roaming": false,
  "roam_threshold": -75,
  "roam_gain": 12
}
```

`POST /api/network-policy` accepts those configuration fields plus optional
`backup_password`. Passwords are not returned by this GET. Missing/blank password
retains it only for the same saved backup SSID; a new SSID needs its password.
Clearing the SSID disables backup Wi-Fi and clears its password. Bands are 0/2/5.
The backup must differ from the primary by SSID or band. Save restarts the ESP.

When disconnected, the device alternates primary/backup attempts every 20 seconds.
Once a profile connects, it stays there until disconnection or restart; it does
not repeatedly probe primary from a healthy backup. Restart begins with primary.
With no backup configured, the existing indefinite primary retries remain.
If automatic recovery AP mode is enabled, its timeout is 45 seconds with backup
configured, allowing both profiles a turn, versus the existing 30 seconds without
backup. Holding BOOT still enters recovery. Neither credential is reset on failure.

Roaming is off by default and stays within the active profile/SSID/band policy.
It requires 10 seconds at/below the configured threshold (-90 to -60 dBm), scans
at most once per minute, and requires two scans to nominate the same AP. The
candidate must use the current authentication mode, improve RSSI by the configured
gain (8-25 dB), and reach at least -70 dBm. A roam attempt pins that candidate;
after 10 seconds of failure, ordinary strongest-AP selection resumes. Strong
links do not scan. Firmware upload/verification pauses roaming. Off-channel scans
and reassociation can interrupt telemetry; this is opt-in experimental behavior,
not seamless handover or a guarantee against ground-station failsafes.

Status/gateway include `wifi_profile`, `wifi_ssid`, `backup_wifi_configured`,
`roaming_enabled`, `wifi_profile_switches`, `roam_scans`, `roam_attempts` and
`roam_scan_errors`. Attempts are not claimed as successful handovers. Counters
reset at boot.

## Configuration backup/restore

- `GET /api/backup`: versioned JSON with format `MAVBridge-config`, version 1,
  `device_name`, `auto_recovery`, `settings` and `network`. Passwords are omitted.
- `GET /api/backup?secrets=1`: explicitly includes primary/backup Wi-Fi passwords
  in readable JSON. The UI leaves this option unchecked by default.
- `POST /api/restore` with `{"backup": <object>, "apply": false}` validates
  without writing/rebooting, returning a preview of names/networks/roaming.
- Repeat with `apply: true` to commit and reboot. The backend validates again;
  preview alone never authorizes an unvalidated write.

Imports reject unsupported formats/versions, invalid values, duplicate fields,
excessive nesting, decoded NUL and oversized requests. Password-free backups can
retain credentials only for the same currently saved SSIDs. When transferring a
configuration to a different device, provide passwords or use an explicit private
password-inclusive backup. The UI requires a preview and confirmation before
restoring. The backup's name is applied too; avoid duplicate device names.

Login key, authenticated gateway pairing, diagnostic history and notes are not
part of this configuration backup. Notes have their own text backup. Restore
does not change the device access key. Pair a different gateway explicitly.

The name, transport settings, recovery option and network policy are committed as
one versioned NVS profile blob. Active configuration stays immutable until reboot.
Firmware 0.5.0 reads older settings on migration; older firmware ignores the new
profile and sees its last legacy settings. Reinstalling 0.5.0 restores its saved
profile. No automatic cross-version downgrade or configuration erasure is done.

## Fleet discovery by name

The existing MAVGW1 LAN announcements now carry optional `device_name` and
`hostname` fields. The gateway accepts old unnamed announcements too. Announcements
continue about every 15-17 seconds after gateway selection, or in manual routing
mode; pending discovery retries use the existing shorter interval. Disabling
gateway pairing stops automatic endpoint selection, not name advertisements.
The ESP also advertises `_mavbridge._tcp` through mDNS alongside `_http._tcp`.

The gateway discovery view filters candidates by name, MAC or IP and can copy a
candidate into the inventory editor. This does not save, apply, pair or reroute
anything automatically. Enter/check the access key, test the saved draft, and
Apply explicitly. Duplicate names are not hardware identity. Unauthenticated
announcements are only hints; names do not change the HMAC routing proof.

Broadcast discovery is local to a broadcast domain, and mDNS needs multicast
reachability/reflectors across VLANs. Manual IP inventory entries remain supported.
This release does not automatically migrate active inventory IPs or routes after
DHCP changes. Keep reservations where routing stability requires them.

## Validation limits

Portable tests cover UTF-8 rejection, roaming thresholds and stable-candidate
decisions. Gateway tests cover named/legacy discovery, unchanged routing proofs,
private-key forwarding, unknown/busy devices, local session enforcement and
simulator write blocking. Physical validation results are recorded in README.md.
Roaming decisions are not a substitute for a controlled moving/weak-signal AP
handover test. Cold power-cycle, range, full router outage and fleet-scale load
tests require the physical test setup and remain tracked in TODO.md.

## Flight-controller reboot (0.5.2)

`POST /api/fc/reboot` requires the device access key, JSON content type and exactly
`{"system_id":2}` (replace 2 with the observed FC ID). No broadcast target is
accepted. The server rechecks a CRC-valid UART heartbeat no older than 3 seconds,
disarmed state, stable identity, no incomplete GCS frame, no update/restart in
progress and no existing request. Multiple autopilot IDs latch a block until ESP
restart. Signed heartbeat links are blocked: this device has no MAVLink signing
key. These are heartbeat-based maintenance guards, not independent proof of
physical safety; use only while disarmed on the bench.

The one-shot command is MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN (246), param1=1,
remaining parameters=0, targeting the detected autopilot component 1. Its source
is system 255, component 191; restrictive FC source/signing policies may reject
it. Normal relayed bytes remain unchanged and UART writes are serialized.
No heartbeat, arm/disarm command, forced reboot or automatic retry is originated.
An authenticated direct HTTP request is independent of gateway app access settings.

Status adds `fc_system_id`, `fc_component_id`, `fc_heartbeat_age_ms`, `fc_armed`,
`fc_reboot_allowed`, `fc_reboot_blocked`, `fc_reboot_pending`, `fc_reboot_status`
and optional numeric `fc_reboot_ack`. Acknowledgement does not prove reboot.
Confirmation requires a subsequent heartbeat and a SYSTEM_TIME boot counter reset
to below 65 seconds. Without prior SYSTEM_TIME, after a counter wrap, or when those
messages are absent, the 60-second request times out unconfirmed. Heartbeat
interruption/recovery is reported separately. Requests have a minimum 10-second
cooldown. Outcome history is RAM-only: if FC telemetry power also restarts the
ESP, reconnect and inspect FC uptime; the ESP cannot retain a confirmed outcome.

The UI requires confirmation identifying the device name and FC system ID.
Unit tests use simulated wire frames only; physical reboot validation is pending.
