#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

// Two scans must nominate the same materially better AP. Strong links never
// roam; a minimum gain and -70 dBm candidate floor avoid trading one weak AP
// for another. Scans and roam attempts are rate-limited by the caller.
typedef struct { unsigned observations; uint8_t bssid[6]; } roam_candidate_t;
static inline bool wifi_roam_better(int current,int candidate,int threshold,int gain)
{
    return current<=threshold && candidate>=-70 && candidate-current>=gain;
}
static inline bool wifi_roam_confirm(roam_candidate_t *state,const uint8_t bssid[6])
{
    if (!state->observations || memcmp(state->bssid,bssid,6)) {
        memcpy(state->bssid,bssid,6); state->observations=1; return false;
    }
    state->observations=2; return true;
}
