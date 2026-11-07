#include "notes.h"
#include "text_valid.h"
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include "esp_log.h"
#include "esp_partition.h"
#include "nvs_flash.h"
#include "nvs.h"

// Existing installations can OTA-upgrade without rewriting their partition table.
// Registration checks flash bounds and all existing partitions before using this
// reserved, previously unused region. New USB installations declare it in CSV.
#define NOTES_ADDRESS 0x612000
#define NOTES_SIZE 0x20000
typedef struct { uint32_t magic, revision, length; char text[]; } note_t;
#define NOTES_MAGIC 0x4e4f5431
static bool available;

void notes_init(void)
{
    const esp_partition_t *p = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_NVS, "notes");
    esp_err_t result = ESP_OK;
    if (!p) result = esp_partition_register_external(NULL, NOTES_ADDRESS, NOTES_SIZE, "notes", ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_NVS, &p);
    if (result == ESP_OK && p && p->address == NOTES_ADDRESS && p->size == NOTES_SIZE)
        result = nvs_flash_init_partition("notes");
    else result = ESP_ERR_INVALID_STATE;
    // Never erase an unrecognized/corrupt notes store automatically.
    available = result == ESP_OK;
    if (!available) ESP_LOGW("notes", "Notes unavailable: %s", esp_err_to_name(result));
}

static esp_err_t load(note_t **out)
{
    nvs_handle_t handle;
    esp_err_t result = nvs_open_from_partition("notes", "drone", NVS_READWRITE, &handle);
    if (result != ESP_OK) return result;
    size_t size = 0;
    result = nvs_get_blob(handle, "text_v1", NULL, &size);
    if (result == ESP_ERR_NVS_NOT_FOUND) {
        *out = calloc(1, sizeof(note_t));
        if (*out) (*out)->magic = NOTES_MAGIC;
        nvs_close(handle);
        return *out ? ESP_OK : ESP_ERR_NO_MEM;
    }
    if (result != ESP_OK || size < sizeof(note_t) || size > sizeof(note_t)+NOTES_MAX_BYTES) {
        nvs_close(handle); return ESP_ERR_INVALID_SIZE;
    }
    note_t *note = malloc(size);
    if (!note) { nvs_close(handle); return ESP_ERR_NO_MEM; }
    result = nvs_get_blob(handle, "text_v1", note, &size);
    nvs_close(handle);
    if (result != ESP_OK || note->magic != NOTES_MAGIC || note->length != size-sizeof(note_t) ||
        !notes_text_valid((unsigned char *)note->text, note->length)) { free(note); return ESP_ERR_INVALID_STATE; }
    *out = note;
    return ESP_OK;
}

static void revision_header(httpd_req_t *req, uint32_t revision)
{
    static char text[24]; snprintf(text, sizeof(text), "\"%lu\"", (unsigned long)revision);
    httpd_resp_set_hdr(req, "ETag", text);
    httpd_resp_set_hdr(req, "X-Notes-Max-Bytes", "16384");
}

esp_err_t notes_get(httpd_req_t *req)
{
    if (!available) return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Notes storage unavailable; existing data was not erased");
    note_t *note = NULL;
    if (load(&note) != ESP_OK) return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Could not read notes");
    revision_header(req, note->revision);
    httpd_resp_set_type(req, "text/plain; charset=utf-8");
    esp_err_t result = httpd_resp_send(req, note->text, note->length);
    free(note);
    return result;
}

esp_err_t notes_save(httpd_req_t *req)
{
    if (!available) return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Notes storage unavailable");
    char type[40], match[24];
    if (httpd_req_get_hdr_value_str(req, "Content-Type", type, sizeof(type)) != ESP_OK ||
        strcmp(type, "text/plain; charset=utf-8") || req->content_len > NOTES_MAX_BYTES ||
        httpd_req_get_hdr_value_str(req, "If-Match", match, sizeof(match)) != ESP_OK)
        return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Use UTF-8 text up to 16384 bytes and If-Match from the notes ETag");
    note_t *old = NULL;
    if (load(&old) != ESP_OK) return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Could not read existing notes");
    char expected[24]; snprintf(expected, sizeof(expected), "\"%lu\"", (unsigned long)old->revision);
    uint32_t revision = old->revision;
    free(old);
    if (strcmp(match, expected)) {
        httpd_resp_set_status(req, "409 Conflict");
        return httpd_resp_sendstr(req, "Notes changed in another session. Download your edits before reloading.");
    }
    if (revision == UINT32_MAX) return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Notes revision limit reached");
    note_t *next = malloc(sizeof(note_t)+req->content_len);
    if (!next) return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Out of memory");
    next->magic = NOTES_MAGIC; next->revision = revision+1; next->length = req->content_len;
    int offset = 0;
    while (offset < req->content_len) {
        int got = httpd_req_recv(req, next->text+offset, req->content_len-offset);
        if (got <= 0) { free(next); return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Incomplete notes"); }
        offset += got;
    }
    if (!notes_text_valid((unsigned char *)next->text, next->length)) {
        free(next); return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Invalid UTF-8 text or control characters");
    }
    nvs_handle_t handle;
    esp_err_t result = nvs_open_from_partition("notes", "drone", NVS_READWRITE, &handle);
    if (result == ESP_OK) {
        result = nvs_set_blob(handle, "text_v1", next, sizeof(note_t)+next->length);
        if (result == ESP_OK) result = nvs_commit(handle);
        nvs_close(handle);
    }
    free(next);
    if (result != ESP_OK) return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Could not save notes");
    revision_header(req, revision+1);
    return httpd_resp_sendstr(req, "Notes saved without restarting telemetry.");
}
