#pragma once
#include <stdbool.h>
#include "esp_http_server.h"
#include "cJSON.h"
void bridge_ota_start_health_check(void);
void bridge_ota_note_status(void);
void bridge_ota_status(cJSON *json);
esp_err_t bridge_ota_upload(httpd_req_t *req);
bool bridge_ota_pending_verification(void);
