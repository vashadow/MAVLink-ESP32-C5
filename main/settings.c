#include "settings.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "sdkconfig.h"
#include "esp_random.h"
#include "bootloader_random.h"
#include "lwip/inet.h"
#include "lwip/sockets.h"
#include "nvs.h"

bridge_settings_t bridge_settings;
static char access_key[64];
static bool auto_recovery;
bool settings_auto_recovery(void) { return auto_recovery; }

bool settings_valid_access_key(const char *key)
{
    if (!key) return false;
    size_t length = strlen(key);
    if (length < 8 || length > 63 || key[0] == ' ' || key[length-1] == ' ') return false;
    for (size_t i = 0; i < length; i++)
        if ((unsigned char)key[i] < 32 || (unsigned char)key[i] > 126) return false;
    return true;
}


static bool valid_ip(const char *text, bool optional)
{
    if (!text[0]) return optional;
    struct in_addr address;
    if (inet_pton(AF_INET, text, &address) != 1) return false;
    uint32_t value = ntohl(address.s_addr);
    // This prototype uses explicit unicast destinations, not multicast/broadcast.
    return value != 0 && value != UINT32_MAX && (value >> 24) < 224 &&
           (value >> 24) != 127 && (value >> 24) != 0;
}

const char *settings_validate(const bridge_settings_t *s)
{
    if (s->version != 1 || !memchr(s->ssid, 0, sizeof(s->ssid)) ||
        !memchr(s->password, 0, sizeof(s->password)) ||
        !memchr(s->primary_ip, 0, sizeof(s->primary_ip)) ||
        !memchr(s->secondary_ip, 0, sizeof(s->secondary_ip))) return "Invalid settings format";
    if (s->band != 0 && s->band != 2 && s->band != 5) return "Invalid Wi-Fi band";
    if (s->ssid[0] && (strlen(s->password) < 8 || strlen(s->password) > 63))
        return "Router password must be 8-63 bytes (WPA2/WPA3)";
    const int bauds[] = {9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600};
    bool baud_ok = false;
    for (size_t i = 0; i < sizeof(bauds)/sizeof(bauds[0]); i++) baud_ok |= s->baud == bauds[i];
    if (!baud_ok) return "Unsupported UART baud";
    if (s->local_port < 1024 || s->local_port > 65535 ||
        s->primary_port < 1024 || s->primary_port > 65535 ||
        s->secondary_port < 1024 || s->secondary_port > 65535) return "Ports must be 1024-65535";
    if (!valid_ip(s->primary_ip, false) || !valid_ip(s->secondary_ip, true))
        return "Enter valid unicast IPv4 destinations";
    if (s->secondary_ip[0] && !strcmp(s->primary_ip, s->secondary_ip) &&
        s->primary_port == s->secondary_port) return "Destinations must differ";
    return NULL;
}

esp_err_t settings_save(const bridge_settings_t *s, bool enable_auto_recovery)
{
    if (settings_validate(s)) return ESP_ERR_INVALID_ARG;
    nvs_handle_t handle;
    esp_err_t result = nvs_open("bridge", NVS_READWRITE, &handle);
    if (result != ESP_OK) return result;
    result = nvs_set_blob(handle, "settings", s, sizeof(*s));
    if (result == ESP_OK) result = nvs_set_u8(handle, "auto_recovery", enable_auto_recovery ? 1 : 0);
    if (result == ESP_OK) result = nvs_commit(handle);
    nvs_close(handle);
    return result;
}

void settings_init(void)
{
    bridge_settings_t defaults = {
        .version = 1, .band = CONFIG_BRIDGE_BAND, .baud = CONFIG_BRIDGE_BAUD,
        .local_port = CONFIG_BRIDGE_LOCAL_PORT, .primary_port = CONFIG_BRIDGE_GCS_PORT,
        .secondary_port = CONFIG_BRIDGE_SECONDARY_PORT,
    };
    strlcpy(defaults.ssid, CONFIG_BRIDGE_SSID, sizeof(defaults.ssid));
    strlcpy(defaults.password, CONFIG_BRIDGE_PASSWORD, sizeof(defaults.password));
    strlcpy(defaults.primary_ip, CONFIG_BRIDGE_GCS_IP, sizeof(defaults.primary_ip));
    strlcpy(defaults.secondary_ip, CONFIG_BRIDGE_SECONDARY_IP, sizeof(defaults.secondary_ip));
    ESP_ERROR_CHECK(settings_validate(&defaults) ? ESP_ERR_INVALID_ARG : ESP_OK);
    nvs_handle_t handle;
    ESP_ERROR_CHECK(nvs_open("bridge", NVS_READWRITE, &handle));
    bridge_settings = defaults;
    size_t size = sizeof(bridge_settings);
    esp_err_t result = nvs_get_blob(handle, "settings", &bridge_settings, &size);
    if (result != ESP_OK || size != sizeof(bridge_settings) || settings_validate(&bridge_settings)) {
        bridge_settings = defaults;
        ESP_ERROR_CHECK(nvs_set_blob(handle, "settings", &bridge_settings, sizeof(bridge_settings)));
    }
    // Separate key preserves the original settings blob and OTA rollback compatibility.
    uint8_t saved_auto_recovery = 0;
    if (nvs_get_u8(handle, "auto_recovery", &saved_auto_recovery) != ESP_OK || saved_auto_recovery > 1)
        saved_auto_recovery = 0;
    auto_recovery = saved_auto_recovery == 1;
    size = sizeof(access_key);
    result = nvs_get_str(handle, "access_key", access_key, &size);
    if (result != ESP_OK || !settings_valid_access_key(access_key)) {
        uint8_t random[16];
        bootloader_random_enable();
        esp_fill_random(random, sizeof(random));
        bootloader_random_disable();
        for (size_t i = 0; i < sizeof(random); i++) snprintf(access_key + 2*i, 3, "%02x", random[i]);
        ESP_ERROR_CHECK(nvs_set_str(handle, "access_key", access_key));
    }
    ESP_ERROR_CHECK(nvs_commit(handle));
    nvs_close(handle);
    // Physical USB console is the provisioning channel. Never return this via HTTP.
    printf("BRIDGE_ACCESS_KEY=%s\n", access_key);
    fflush(stdout);
}

const char *settings_access_key(void) { return access_key; }

// Keep the active key immutable until reboot, including for recovery Wi-Fi.
esp_err_t settings_save_access_key(const char *key)
{
    if (!settings_valid_access_key(key)) return ESP_ERR_INVALID_ARG;
    nvs_handle_t handle;
    esp_err_t result = nvs_open("bridge", NVS_READWRITE, &handle);
    if (result != ESP_OK) return result;
    result = nvs_set_str(handle, "access_key", key);
    if (result == ESP_OK) result = nvs_commit(handle);
    nvs_close(handle);
    return result;
}
