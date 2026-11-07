#pragma once
#include "cJSON.h"

void diagnostics_init(void);
void diagnostics_status(cJSON *status);
void diagnostics_update_selected(const char *version, const char *slot);
