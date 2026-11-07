#include "ota.h"
#include "diagnostics.h"
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#include "esp_app_desc.h"
#include "esp_image_format.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static atomic_bool status_seen;

static bool pending(void)
{
    esp_ota_img_states_t state;
    return esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) == ESP_OK &&
           state == ESP_OTA_IMG_PENDING_VERIFY;
}

bool bridge_ota_pending_verification(void) { return pending(); }

static void health_task(void *arg)
{
    // Initialization has completed. Require a working authenticated management link
    // after 30 seconds before accepting this image; otherwise roll back in 120s.
    for (int seconds = 0; seconds < 120; seconds++) {
        vTaskDelay(pdMS_TO_TICKS(1000));
        if (seconds >= 29 && atomic_load(&status_seen)) {
            if (esp_ota_mark_app_valid_cancel_rollback() == ESP_OK) vTaskDelete(NULL);
            break;
        }
    }
    esp_ota_mark_app_invalid_rollback_and_reboot();
    esp_restart(); // Pending image also rolls back on reset if explicit rollback fails.
}

void bridge_ota_start_health_check(void)
{
    if (pending()) configASSERT(xTaskCreate(health_task, "ota_health", 3072, NULL, 2, NULL) == pdPASS);
}

void bridge_ota_note_status(void)
{
    if (esp_timer_get_time() >= 30000000) atomic_store(&status_seen, true);
}

void bridge_ota_status(cJSON *j)
{
    const esp_partition_t *running = esp_ota_get_running_partition();
    cJSON_AddStringToObject(j, "firmware_version", esp_app_get_description()->version);
    cJSON_AddStringToObject(j, "firmware_slot", running->label);
    esp_ota_img_states_t state;
    esp_err_t result = esp_ota_get_state_partition(running, &state);
    const char *name = "unavailable";
    if (running->subtype == ESP_PARTITION_SUBTYPE_APP_FACTORY) name = "factory";
    else if (result == ESP_OK) {
        switch (state) {
        case ESP_OTA_IMG_NEW: name = "new"; break;
        case ESP_OTA_IMG_PENDING_VERIFY: name = "pending_verify"; break;
        case ESP_OTA_IMG_VALID: name = "valid"; break;
        case ESP_OTA_IMG_INVALID: name = "invalid"; break;
        case ESP_OTA_IMG_ABORTED: name = "aborted"; break;
        default: name = "undefined"; break;
        }
    }
    cJSON_AddStringToObject(j, "firmware_state", name);
    cJSON_AddBoolToObject(j, "firmware_confirmed", result == ESP_OK && state == ESP_OTA_IMG_VALID);
    cJSON_AddBoolToObject(j, "firmware_pending_verify", pending());
    diagnostics_status(j);
    cJSON_AddNumberToObject(j, "uptime_seconds", esp_timer_get_time() / 1000000);
}

static bool receive(httpd_req_t *req, char *buffer, int size)
{
    int offset = 0;
    while (offset < size) {
        int got = httpd_req_recv(req, buffer + offset, size - offset);
        if (got <= 0) return false;
        offset += got;
    }
    return true;
}

esp_err_t bridge_ota_upload(httpd_req_t *req)
{
    if (pending()) return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Wait for firmware verification before uploading again");
    char type[48];
    if (httpd_req_get_hdr_value_str(req, "Content-Type", type, sizeof(type)) != ESP_OK ||
        strcmp(type, "application/octet-stream"))
        return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Upload the application .bin as application/octet-stream");
    const esp_partition_t *target = esp_ota_get_next_update_partition(NULL);
    const int prefix_size = sizeof(esp_image_header_t) + sizeof(esp_image_segment_header_t) + sizeof(esp_app_desc_t);
    if (!target || req->content_len < prefix_size || req->content_len > target->size)
        return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Invalid firmware size");
    char *buffer = malloc(4096);
    if (!buffer) return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Out of memory");
    if (!receive(req, buffer, prefix_size)) {
        free(buffer);
        return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Incomplete firmware header");
    }
    esp_image_header_t image;
    esp_app_desc_t app;
    memcpy(&image, buffer, sizeof(image));
    memcpy(&app, buffer + sizeof(image) + sizeof(esp_image_segment_header_t), sizeof(app));
    if (image.magic != ESP_IMAGE_HEADER_MAGIC || app.magic_word != ESP_APP_DESC_MAGIC_WORD ||
        memcmp(app.project_name, esp_app_get_description()->project_name, sizeof(app.project_name))) {
        free(buffer);
        return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Wrong application image");
    }
    esp_ota_handle_t handle;
    esp_err_t result = esp_ota_begin(target, OTA_WITH_SEQUENTIAL_WRITES, &handle);
    if (result != ESP_OK) {
        free(buffer);
        return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Could not start update");
    }
    int offset = prefix_size;
    result = esp_ota_write(handle, buffer, prefix_size);
    while (result == ESP_OK && offset < req->content_len) {
        int count = req->content_len - offset;
        if (count > 4096) count = 4096;
        if (!receive(req, buffer, count)) { result = ESP_FAIL; break; }
        result = esp_ota_write(handle, buffer, count);
        offset += count;
    }
    free(buffer);
    if (result != ESP_OK) {
        esp_ota_abort(handle);
        return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Upload interrupted or write failed; existing firmware retained");
    }
    result = esp_ota_end(handle); // Validates image, target chip and embedded checksum/hash.
    if (result != ESP_OK) return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Firmware validation failed; existing firmware retained");
    if (esp_ota_set_boot_partition(target) != ESP_OK)
        return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Could not select new firmware");
    app.version[sizeof(app.version)-1] = 0;
    diagnostics_update_selected(app.version, target->label);
    return httpd_resp_sendstr(req, "Firmware installed. Restarting. Keep this page open to verify the new firmware.");
}
