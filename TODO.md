# Development TODO

## Completed in 0.4.4 (2026-11-06)

- [x] Boot and update diagnostics: reset reason, actual OTA verification state,
  running/selected slots, persistent boot count and last accepted update target.
- [x] Link health: traffic rates, recent activity, Wi-Fi disconnect reasons,
  UART driver errors and UDP errors/drops, in the device API/UI and gateway.

## Planned

- [ ] Configuration export/import with validation and credential handling.
- [ ] Identify a telemetry device by blinking its LED from management tools.
- [ ] Wi-Fi roaming, with measured thresholds and safeguards against flapping.
- [ ] Backup Wi-Fi network with clear fallback behavior.
- [ ] Fleet discovery by device name, retaining manual IP settings.
- [ ] Drone notes page: equipment, maintenance, issues and general notes.
  Target about 16 KiB of text in separate persistent storage; explicit Save,
  no reboot, unsaved-change warning, saved indication, API and backup support.
  Load notes into RAM only when needed; preserve OTA space and configuration storage.

## Validation still needed

- [ ] Multiple physical drones under sustained load (simulator coverage exists).
- [ ] Controlled network outage/recovery and range tests when the network is available.
- [ ] Cold power-cycle verification of each new firmware release.

Keep aircraft commands/testing in ground-station or gateway tools. The ESP web
page and API manage the telemetry device.
