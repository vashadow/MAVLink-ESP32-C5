#pragma once
#include "esp_http_server.h"
#define NOTES_MAX_BYTES 16384
void notes_init(void);
esp_err_t notes_get(httpd_req_t *req);
esp_err_t notes_save(httpd_req_t *req);
