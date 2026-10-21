#pragma once
#include <stdbool.h>
#include "cJSON.h"
#include "esp_err.h"
#include "lwip/sockets.h"
void discovery_init(void);
void discovery_start(void);
void discovery_reset(void);
void discovery_status(cJSON *j);
esp_err_t discovery_save(bool enabled, const char *gateway);
bool discovery_destination(struct sockaddr_in *out);
