#pragma once
#include <stdint.h>

// Unsigned subtraction handles a single 32-bit counter wrap between samples.
static inline double link_rate(uint32_t current, uint32_t previous, uint32_t elapsed_ms)
{
    return elapsed_ms ? (double)(uint32_t)(current - previous) * 1000.0 / elapsed_ms : 0;
}
