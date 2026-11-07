#pragma once
#include <stdbool.h>
#include "esp_http_server.h"
esp_err_t management_network_get(httpd_req_t *req);
esp_err_t management_network_save(httpd_req_t *req, bool *restart);
esp_err_t management_backup(httpd_req_t *req);
esp_err_t management_restore(httpd_req_t *req, bool *restart);
