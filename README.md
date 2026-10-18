# MAVLink ESP32-C5

Experimental transparent UART/UDP bridge for a Seeed Studio XIAO ESP32-C5,
Pixhawk running Skybrush ArduCopter, and a router-connected ground station.

## Status

Initial source scaffold. **Compiled successfully for ESP32-C5 with ESP-IDF 6.1;
not hardware-tested or flight-qualified.** Both the empty-settings build and a
full bridge build with a dummy SSID passed. The latter image is 960,240 bytes
and fits the default 1 MiB application partition (8% remaining).
Local sdkconfig currently uses `BENCH_TEST_NOT_CONFIGURED` as a placeholder SSID.
Configure actual settings before flashing. The current build uses generic 2 MiB
flash settings; board-specific flash/console settings still need verification.
This application is newly written; no DroneBridge or Skybrush source is bundled.
No project license has been selected yet.

Implemented in this prototype: Wi-Fi station mode with DHCP, selectable band,
connection retries, UART1, and two optional fixed UDP destinations. MAVLink bytes
are forwarded without parsing or rewriting, including extensions and signatures.
Wi-Fi credentials are compiled into the firmware; keep sdkconfig and binaries private.

Not implemented: web provisioning, dynamic endpoint discovery, bridge status messages,
OTA, fleet tooling, power control, or independent radio failover. UDP is unreliable;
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
IPv4 addresses. Use a DHCP reservation for the GCS. Defaults: bridge receives UDP
14555; primary GCS listens on 14550. Optional secondary receives on 14551, useful
for Mission Planner alongside Skybrush on one computer. Configure each application
accordingly. Incoming traffic is accepted only from configured GCS IPs; this is
not cryptographic authentication. Use a trusted WPA2/WPA3 network.

## Bench wiring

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
