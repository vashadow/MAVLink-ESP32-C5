#include "diagnostics.h"
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include "esp_app_desc.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "nvs.h"

// One versioned blob keeps the journal coherent. Writes occur only at boot and
// after accepting an update, never during status polling or ordinary traffic.
typedef struct {
    uint32_t format, boots;
    char previous_version[32], expected_version[32], expected_slot[17];
} journal_t;
static journal_t journal;
static bool journal_saved;
static char previous_version[32], expected_version[32], expected_slot[17];

static bool save(void)
{
    nvs_handle_t handle;
    esp_err_t result = nvs_open("diagnostics", NVS_READWRITE, &handle);
    if (result != ESP_OK) return false;
    result = nvs_set_blob(handle, "journal", &journal, sizeof(journal));
    if (result == ESP_OK) result = nvs_commit(handle);
    nvs_close(handle);
    if (result != ESP_OK) ESP_LOGW("diagnostics", "Journal unavailable: %s", esp_err_to_name(result));
    return result == ESP_OK;
}

void diagnostics_init(void)
{
    nvs_handle_t handle;
    size_t size = sizeof(journal);
    if (nvs_open("diagnostics", NVS_READONLY, &handle) == ESP_OK) {
        if (nvs_get_blob(handle, "journal", &journal, &size) != ESP_OK ||
            size != sizeof(journal) || journal.format != 1) memset(&journal, 0, sizeof(journal));
        nvs_close(handle);
    }
    journal.previous_version[31] = journal.expected_version[31] = journal.expected_slot[16] = 0;
    strlcpy(previous_version, journal.previous_version, sizeof(previous_version));
    strlcpy(expected_version, journal.expected_version, sizeof(expected_version));
    strlcpy(expected_slot, journal.expected_slot, sizeof(expected_slot));
    journal.format = 1;
    if (journal.boots != UINT32_MAX) journal.boots++;
    strlcpy(journal.previous_version, esp_app_get_description()->version, sizeof(journal.previous_version));
    journal_saved = save();
}

void diagnostics_update_selected(const char *version, const char *slot)
{
    strlcpy(journal.expected_version, version, sizeof(journal.expected_version));
    strlcpy(journal.expected_slot, slot, sizeof(journal.expected_slot));
    // This runs on the same HTTP server task as diagnostics_status.
    journal_saved = save();
}

static const char *reset_name(esp_reset_reason_t reason)
{
    switch (reason) {
    case ESP_RST_POWERON: return "power on";
    case ESP_RST_EXT: return "external reset";
    case ESP_RST_SW: return "software restart";
    case ESP_RST_PANIC: return "panic";
    case ESP_RST_INT_WDT: return "interrupt watchdog";
    case ESP_RST_TASK_WDT: return "task watchdog";
    case ESP_RST_WDT: return "watchdog";
    case ESP_RST_DEEPSLEEP: return "deep sleep";
    case ESP_RST_BROWNOUT: return "brownout";
    case ESP_RST_SDIO: return "SDIO reset";
    case ESP_RST_USB: return "USB reset";
    case ESP_RST_JTAG: return "JTAG reset";
    case ESP_RST_EFUSE: return "eFuse error";
    case ESP_RST_PWR_GLITCH: return "power glitch";
    case ESP_RST_CPU_LOCKUP: return "CPU lockup";
    default: return "unknown";
    }
}

void diagnostics_status(cJSON *j)
{
    const esp_partition_t *running = esp_ota_get_running_partition();
    const esp_partition_t *selected = esp_ota_get_boot_partition();
    cJSON_AddStringToObject(j, "reset_reason", reset_name(esp_reset_reason()));
    cJSON_AddNumberToObject(j, "reset_reason_code", esp_reset_reason());
    cJSON_AddStringToObject(j, "boot_selected_slot", selected ? selected->label : "unknown");
    cJSON_AddNumberToObject(j, "boot_count", journal.boots);
    cJSON_AddBoolToObject(j, "diagnostics_saved", journal_saved);
    cJSON_AddStringToObject(j, "previous_firmware_version", previous_version);
    // Captured at boot: a newly staged update must not make the current image
    // look like a failed update while its scheduled reboot is still pending.
    cJSON_AddStringToObject(j, "boot_expected_version", expected_version);
    cJSON_AddStringToObject(j, "boot_expected_slot", expected_slot);
    cJSON_AddBoolToObject(j, "boot_unexpected_image", expected_slot[0] &&
        (strcmp(expected_slot, running->label) || strcmp(expected_version, esp_app_get_description()->version)));
    cJSON_AddNumberToObject(j, "free_heap_bytes", esp_get_free_heap_size());
    cJSON_AddNumberToObject(j, "minimum_free_heap_bytes", esp_get_minimum_free_heap_size());
    cJSON_AddStringToObject(j, "idf_version", esp_get_idf_version());
}
