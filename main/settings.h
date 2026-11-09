#pragma once
#include <stdbool.h>
#include "cJSON.h"
#include <stdint.h>
#include "esp_err.h"
#include "destination_host.h"
#include "device_name.h"

typedef struct {
    uint32_t version;
    char ssid[33];
    char password[64];
    char primary_ip[DESTINATION_HOST_SIZE];
    char secondary_ip[DESTINATION_HOST_SIZE];
    int band;
    int baud;
    int local_port;
    int primary_port;
    int secondary_port;
} bridge_settings_t;

typedef struct {
    uint32_t version;
    char backup_ssid[33], backup_password[64];
    int backup_band;
    bool roaming;
    int roam_threshold, roam_gain;
} network_policy_t;
extern network_policy_t network_policy;
const char *network_policy_validate(const network_policy_t *policy, const bridge_settings_t *settings);
esp_err_t settings_save_profile(const bridge_settings_t *settings, bool auto_recovery,
                               const char *name, const network_policy_t *policy);
void bridge_identify(unsigned seconds);
void bridge_network_pause(bool paused);

typedef struct {
    uint32_t uart_rx;
    uint32_t uart_tx;
    uint32_t udp_rx;
    uint32_t udp_tx;
    uint32_t udp_tx_errors;
} bridge_stats_t;

extern bridge_settings_t bridge_settings;
const char *settings_validate(const bridge_settings_t *settings);
void settings_init(void);
esp_err_t settings_save(const bridge_settings_t *settings, bool auto_recovery);
bool settings_auto_recovery(void);
const char *settings_access_key(void);
bool settings_valid_access_key(const char *key);
esp_err_t settings_save_access_key(const char *key);
const char *settings_device_name(void);
const char *settings_hostname(void);
esp_err_t settings_save_device_name(const char *name);
void bridge_get_stats(bridge_stats_t *stats);
void bridge_link_status(cJSON *status);
bool bridge_in_recovery(void);
void settings_web_start(void);

void bridge_fc_status(cJSON *status);
const char *bridge_fc_reboot(unsigned target);
