#include "settings.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "sdkconfig.h"
#include "esp_random.h"
#include "esp_mac.h"
#include "bootloader_random.h"
#include "lwip/inet.h"
#include "lwip/sockets.h"
#include "nvs.h"

bridge_settings_t bridge_settings;
network_policy_t network_policy = {.version=1, .backup_band=0, .roam_threshold=-75, .roam_gain=12};
typedef struct {
    uint32_t version;
    bridge_settings_t settings;
    network_policy_t network;
    char name[DEVICE_NAME_SIZE];
    bool auto_recovery;
} profile_t;

const char *network_policy_validate(const network_policy_t *p, const bridge_settings_t *s)
{
    if (p->version != 1 || !memchr(p->backup_ssid, 0, sizeof(p->backup_ssid)) ||
        !memchr(p->backup_password, 0, sizeof(p->backup_password))) return "Invalid network policy format";
    if (p->backup_band != 0 && p->backup_band != 2 && p->backup_band != 5) return "Invalid backup band";
    if (p->backup_ssid[0] && (!s->ssid[0] || strlen(p->backup_password)<8 || strlen(p->backup_password)>63))
        return "Backup Wi-Fi needs a primary network and an 8-63 byte password";
    if (p->backup_ssid[0] && !strcmp(p->backup_ssid, s->ssid) && p->backup_band==s->band)
        return "Backup network must differ by SSID or band";
    if (p->roam_threshold < -90 || p->roam_threshold > -60 || p->roam_gain < 8 || p->roam_gain > 25)
        return "Roaming threshold must be -90 to -60 dBm and gain 8-25 dB";
    return NULL;
}

esp_err_t settings_save_profile(const bridge_settings_t *s, bool recovery, const char *name, const network_policy_t *p)
{
    if (settings_validate(s) || !device_name_valid(name) || network_policy_validate(p,s)) return ESP_ERR_INVALID_ARG;
    profile_t profile = {.version=1, .settings=*s, .network=*p, .auto_recovery=recovery};
    strlcpy(profile.name, name, sizeof(profile.name));
    nvs_handle_t handle;
    esp_err_t result=nvs_open("bridge",NVS_READWRITE,&handle);
    if (result!=ESP_OK) return result;
    result=nvs_set_blob(handle,"profile_v1",&profile,sizeof(profile));
    if (result==ESP_OK) result=nvs_commit(handle);
    nvs_close(handle);
    return result;
}
static char access_key[64];
static bool auto_recovery;
static char device_name[DEVICE_NAME_SIZE], hostname[DEVICE_NAME_SIZE];
const char *settings_device_name(void) { return device_name; }
const char *settings_hostname(void) { return hostname; }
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


// Keep the original layout readable, without overwriting it during migration.
typedef struct {
    uint32_t version;
    char ssid[33], password[64], primary_ip[16], secondary_ip[16];
    int band, baud, local_port, primary_port, secondary_port;
} legacy_settings_t;

const char *settings_validate(const bridge_settings_t *s)
{
    if (s->version != 2 || !memchr(s->ssid, 0, sizeof(s->ssid)) ||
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
    if (!destination_host_valid(s->primary_ip, false) || !destination_host_valid(s->secondary_ip, true))
        return "Enter unicast IPv4 addresses or DNS hostnames (up to 253 characters, no URL or port)";
    if (s->secondary_ip[0] && !strcmp(s->primary_ip, s->secondary_ip) &&
        s->primary_port == s->secondary_port) return "Destinations must differ";
    return NULL;
}

esp_err_t settings_save(const bridge_settings_t *s, bool enable_auto_recovery)
{
    return settings_save_profile(s, enable_auto_recovery, settings_device_name(), &network_policy);
}

void settings_init(void)
{
    bridge_settings_t defaults = {
        .version = 2, .band = CONFIG_BRIDGE_BAND, .baud = CONFIG_BRIDGE_BAUD,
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
    size_t name_size = sizeof(device_name);
    if (nvs_get_str(handle, "device_name", device_name, &name_size) != ESP_OK || !device_name_valid(device_name)) {
        uint8_t mac[6];
        ESP_ERROR_CHECK(esp_read_mac(mac, ESP_MAC_WIFI_STA));
        snprintf(device_name, sizeof(device_name), "MAVBridge-%02x%02x%02x%02x%02x%02x",
                 mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
        ESP_ERROR_CHECK(nvs_set_str(handle, "device_name", device_name));
    }
    device_name_hostname(device_name, hostname);
    bridge_settings = defaults;
    size_t size = sizeof(bridge_settings);
    esp_err_t result = nvs_get_blob(handle, "settings_v2", &bridge_settings, &size);
    if (result != ESP_OK || size != sizeof(bridge_settings) || settings_validate(&bridge_settings)) {
        bridge_settings = defaults;
        legacy_settings_t old = {0};
        size = sizeof(old);
        result = nvs_get_blob(handle, "settings", &old, &size);
        if (result == ESP_OK && size == sizeof(old) && old.version == 1 &&
            memchr(old.ssid, 0, sizeof(old.ssid)) && memchr(old.password, 0, sizeof(old.password)) &&
            memchr(old.primary_ip, 0, sizeof(old.primary_ip)) && memchr(old.secondary_ip, 0, sizeof(old.secondary_ip))) {
            bridge_settings_t migrated = defaults;
            strlcpy(migrated.ssid, old.ssid, sizeof(migrated.ssid));
            strlcpy(migrated.password, old.password, sizeof(migrated.password));
            strlcpy(migrated.primary_ip, old.primary_ip, sizeof(migrated.primary_ip));
            strlcpy(migrated.secondary_ip, old.secondary_ip, sizeof(migrated.secondary_ip));
            migrated.band = old.band; migrated.baud = old.baud; migrated.local_port = old.local_port;
            migrated.primary_port = old.primary_port; migrated.secondary_port = old.secondary_port;
            if (!settings_validate(&migrated)) bridge_settings = migrated;
        }
        ESP_ERROR_CHECK(nvs_set_blob(handle, "settings_v2", &bridge_settings, sizeof(bridge_settings)));
    }
    // Separate key preserves the original settings blob and OTA rollback compatibility.
    uint8_t saved_auto_recovery = 0;
    if (nvs_get_u8(handle, "auto_recovery", &saved_auto_recovery) != ESP_OK || saved_auto_recovery > 1)
        saved_auto_recovery = 0;
    auto_recovery = saved_auto_recovery == 1;
    profile_t profile;
    size = sizeof(profile);
    if (nvs_get_blob(handle,"profile_v1",&profile,&size)==ESP_OK && size==sizeof(profile) &&
        profile.version==1 && memchr(profile.name,0,sizeof(profile.name)) &&
        !settings_validate(&profile.settings) && device_name_valid(profile.name) &&
        !network_policy_validate(&profile.network,&profile.settings)) {
        bridge_settings=profile.settings; network_policy=profile.network; auto_recovery=profile.auto_recovery;
        strlcpy(device_name,profile.name,sizeof(device_name));
        device_name_hostname(device_name,hostname);
    }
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

// A separate NVS key keeps all previous configuration blobs rollback-compatible.
// Active identity stays immutable until reboot, like the transport settings.
esp_err_t settings_save_device_name(const char *name)
{
    return settings_save_profile(&bridge_settings, settings_auto_recovery(), name, &network_policy);
}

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
