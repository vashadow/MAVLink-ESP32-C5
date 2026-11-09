# Development TODO

## Completed in 0.4.4 (2026-11-06)

- [x] Boot and update diagnostics: reset reason, actual OTA verification state,
  running/selected slots, persistent boot count and last accepted update target.
- [x] Link health: traffic rates, recent activity, Wi-Fi disconnect reasons,
  UART driver errors and UDP errors/drops, in the device API/UI and gateway.

## Completed in 0.5.0 (2026-11-06)

- [x] Configuration export/import with validation and credential handling.
- [x] Identify a telemetry device by blinking its LED from management tools.
- [x] Wi-Fi roaming, with measured thresholds and safeguards against flapping.
- [x] Backup Wi-Fi network with clear fallback behavior.
- [x] Fleet discovery by device name, retaining manual IP settings.
- [x] Drone notes page: equipment, maintenance, issues and general notes.
  Target about 16 KiB of text in separate persistent storage; explicit Save,
  no reboot, unsaved-change warning, saved indication, API and backup support.
  Load notes into RAM only when needed; preserve OTA space and configuration storage.

Implementation/API details: [device management](docs/device-management.md).
Roaming is opt-in and remains off on both bench devices. Backup Wi-Fi is also
disabled after testing; original network settings and notes were restored.

## Validation still needed

- [ ] Fleet-scale physical load tests (two devices have been bench-checked; the
  isolated ten-drone simulator remains covered by regression tests).
- [ ] Controlled weak-signal handover between real access points; policy and
  strong-link no-scan behavior have been tested.
- [ ] Owner visual confirmation of the rapid identify LED pattern.
- [ ] Full network outage/recovery and range tests when the network is available.
  Isolated unavailable-primary to working-backup fallback has passed.
- [ ] Cold power-cycle verification of each new firmware release.

Keep aircraft testing/control in ground-station or gateway tools. The ESP web
page/API manage the telemetry device, with the explicit guarded FC reboot
maintenance action added in 0.5.2.

- [x] Install 0.5.2 on both devices and confirm OTA, telemetry and settings/notes preservation.
- [ ] Bench-verify FC reboot, heartbeat recovery and boot-time confirmation.
