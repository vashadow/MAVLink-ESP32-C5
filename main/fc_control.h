#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
// Portable observer; caller serializes access. Transport bytes are never modified.
typedef struct { uint8_t data[280]; unsigned used, total; } fc_frame_t;
typedef struct {
    fc_frame_t rx, uplink;
    uint8_t system, component, sequence, ack;
    bool seen, armed, signed_link, ambiguous, boot_seen, active, gap, ack_seen, heartbeat_after_request;
    uint32_t heartbeat_at, conflict_at, requested_at, boot_ms, initial_boot;
    const char *result;
} fc_control_t;
void fc_observe(fc_control_t *s, const uint8_t *data, size_t size, uint32_t now);
void fc_uplink(fc_control_t *s, const uint8_t *data, size_t size);
void fc_tick(fc_control_t *s, uint32_t now);
const char *fc_blocked(fc_control_t *s, uint32_t now);
// Returns 41-byte MAVLink 1 COMMAND_LONG, or zero. No automatic retries.
size_t fc_reboot(fc_control_t *s, uint8_t target, uint32_t now, uint8_t packet[41]);
