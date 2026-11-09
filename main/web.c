#include "ota.h"
#include "notes.h"
#include "management.h"
#include "discovery.h"
#include "destinations.h"
#include "esp_ota_ops.h"
#include "settings.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"
#include "esp_http_server.h"
#include "esp_netif.h"
#include "esp_system.h"
#include "esp_wifi.h"
#include "mdns.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

extern const unsigned char index_start[] asm("_binary_index_html_start");
extern const unsigned char index_end[] asm("_binary_index_html_end");
static bool reboot_pending;

static void headers(httpd_req_t *req)
{
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    httpd_resp_set_hdr(req, "X-Content-Type-Options", "nosniff");
    httpd_resp_set_hdr(req, "X-Frame-Options", "DENY");
    httpd_resp_set_hdr(req, "Content-Security-Policy", "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'");
}

static bool authorized(httpd_req_t *req)
{
    char key[64] = {0};
    size_t length = httpd_req_get_hdr_value_len(req, "X-Bridge-Key");
    if (length < 8 || length > 63 ||
        httpd_req_get_hdr_value_str(req, "X-Bridge-Key", key, sizeof(key)) != ESP_OK) {
        httpd_resp_send_err(req, HTTPD_401_UNAUTHORIZED, "Access key required");
        return false;
    }
    unsigned diff = length ^ strlen(settings_access_key());
    for (int i = 0; i < 63; i++) diff |= key[i] ^ settings_access_key()[i];
    if (diff) httpd_resp_send_err(req, HTTPD_401_UNAUTHORIZED, "Invalid access key");
    return diff == 0;
}

static esp_err_t send_json(httpd_req_t *req, cJSON *object)
{
    if (!object) return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Out of memory");
    char *text = cJSON_PrintUnformatted(object);
    cJSON_Delete(object);
    if (!text) return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Out of memory");
    httpd_resp_set_type(req, "application/json");
    esp_err_t result = httpd_resp_send(req, text, HTTPD_RESP_USE_STRLEN);
    free(text);
    return result;
}

static esp_err_t index_page(httpd_req_t *req)
{
    headers(req);
    httpd_resp_set_type(req, "text/html; charset=utf-8");
    return httpd_resp_send(req, (const char *)index_start, index_end-index_start);
}

static void add_identity(cJSON *j)
{
    cJSON_AddStringToObject(j, "device_name", settings_device_name());
    cJSON_AddStringToObject(j, "hostname", settings_hostname());
    char host[MDNS_NAME_BUF_LEN] = {0}, address[MDNS_NAME_BUF_LEN+7] = {0};
    if (mdns_hostname_get(host) == ESP_OK && host[0])
        snprintf(address, sizeof(address), "%s.local", host);
    cJSON_AddStringToObject(j, "mdns_hostname", address);
}

// Only the already-advertised name is public, so the login page identifies its device.
static esp_err_t get_identity(httpd_req_t *req)
{
    headers(req);
    cJSON *j = cJSON_CreateObject();
    if (j) add_identity(j);
    return send_json(req, j);
}

static esp_err_t get_settings(httpd_req_t *req)
{
    headers(req);
    if (!authorized(req)) return ESP_OK;
    cJSON *j = cJSON_CreateObject();
    if (!j) return send_json(req, NULL);
    add_identity(j);
    cJSON_AddStringToObject(j, "ssid", bridge_settings.ssid);
    cJSON_AddBoolToObject(j, "password_set", bridge_settings.password[0] != 0);
    cJSON_AddNumberToObject(j, "band", bridge_settings.band);
    cJSON_AddNumberToObject(j, "baud", bridge_settings.baud);
    cJSON_AddNumberToObject(j, "local_port", bridge_settings.local_port);
    cJSON_AddStringToObject(j, "primary_ip", bridge_settings.primary_ip);
    cJSON_AddNumberToObject(j, "primary_port", bridge_settings.primary_port);
    cJSON_AddStringToObject(j, "secondary_ip", bridge_settings.secondary_ip);
    cJSON_AddNumberToObject(j, "secondary_port", bridge_settings.secondary_port);
    cJSON_AddBoolToObject(j, "auto_recovery", settings_auto_recovery());
    return send_json(req, j);
}

static esp_err_t get_status(httpd_req_t *req)
{
    headers(req);
    if (!authorized(req)) return ESP_OK;
    cJSON *j = cJSON_CreateObject();
    if (!j) return send_json(req, NULL);
    add_identity(j);
    wifi_ap_record_t ap;
    bool connected = esp_wifi_sta_get_ap_info(&ap) == ESP_OK;
    cJSON_AddBoolToObject(j, "connected", connected);
    cJSON_AddBoolToObject(j, "recovery", bridge_in_recovery());
    cJSON_AddBoolToObject(j, "auto_recovery", settings_auto_recovery());
    if (connected) {
        cJSON_AddNumberToObject(j, "channel", ap.primary);
        cJSON_AddNumberToObject(j, "rssi", ap.rssi);
        char bssid[18];
        snprintf(bssid, sizeof(bssid), "%02X:%02X:%02X:%02X:%02X:%02X",
                 ap.bssid[0], ap.bssid[1], ap.bssid[2], ap.bssid[3], ap.bssid[4], ap.bssid[5]);
        cJSON_AddStringToObject(j, "bssid", bssid);
    }
    esp_netif_ip_info_t ip = {0};
    esp_netif_t *netif = esp_netif_get_handle_from_ifkey(bridge_in_recovery() ? "WIFI_AP_DEF" : "WIFI_STA_DEF");
    if (netif) esp_netif_get_ip_info(netif, &ip);
    char ip_text[16];
    snprintf(ip_text, sizeof(ip_text), IPSTR, IP2STR(&ip.ip));
    cJSON_AddStringToObject(j, "ip", ip_text);
    bridge_stats_t stats;
    bridge_get_stats(&stats);
    cJSON_AddNumberToObject(j, "uart_rx_bytes", stats.uart_rx);
    cJSON_AddNumberToObject(j, "uart_tx_bytes", stats.uart_tx);
    cJSON_AddNumberToObject(j, "udp_rx_packets", stats.udp_rx);
    cJSON_AddNumberToObject(j, "udp_tx_packets", stats.udp_tx);
    cJSON_AddNumberToObject(j, "udp_tx_errors", stats.udp_tx_errors);
    bridge_ota_note_status();
    bridge_ota_status(j);
    bridge_link_status(j);
    bridge_fc_status(j);
    cJSON_AddNumberToObject(j,"local_port",bridge_settings.local_port);
    discovery_status(j);
    destinations_status(j);
    cJSON_AddBoolToObject(j, "reboot_pending", reboot_pending);
    return send_json(req, j);
}

static bool string_field(cJSON *j, const char *name, char *out, size_t size)
{
    cJSON *v = cJSON_GetObjectItemCaseSensitive(j, name);
    if (!cJSON_IsString(v) || strlen(v->valuestring) >= size) return false;
    strlcpy(out, v->valuestring, size);
    return true;
}

static bool int_field(cJSON *j, const char *name, int *out)
{
    cJSON *v = cJSON_GetObjectItemCaseSensitive(j, name);
    if (!cJSON_IsNumber(v) || !isfinite(v->valuedouble) || v->valuedouble < 0 ||
        v->valuedouble > 1000000 || v->valuedouble != (double)v->valueint) return false;
    *out = v->valueint;
    return true;
}

static void restart_task(void *arg)
{
    vTaskDelay(pdMS_TO_TICKS(2000));
    esp_restart();
}

static esp_err_t reboot_module(httpd_req_t *req)
{
    headers(req);
    if (!authorized(req)) return ESP_OK;
    if (reboot_pending || req->content_len != 0)
        return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Reboot pending or unexpected request body");
    reboot_pending = true;
    esp_err_t result = httpd_resp_sendstr(req, "Telemetry module restarting in two seconds.");
    if (xTaskCreate(restart_task, "restart", 2048, NULL, 2, NULL) != pdPASS) esp_restart();
    return result;
}

static esp_err_t upload_firmware(httpd_req_t *req)
{
    headers(req);
    if (!authorized(req)) return ESP_OK;
    if (reboot_pending) return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Reboot already pending");
    bridge_network_pause(true);
    esp_err_t result = bridge_ota_upload(req);
    bridge_network_pause(false);
    // Only successful upload selects a different boot partition.
    if (esp_ota_get_boot_partition() != esp_ota_get_running_partition()) {
        reboot_pending = true;
        if (xTaskCreate(restart_task, "restart", 2048, NULL, 2, NULL) != pdPASS) esp_restart();
    }
    return result;
}

static esp_err_t change_access_key(httpd_req_t *req)
{
    headers(req);
    if (!authorized(req)) return ESP_OK;
    if (reboot_pending) return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Reboot already pending");
    char type[48];
    if (httpd_req_get_hdr_value_str(req, "Content-Type", type, sizeof(type)) != ESP_OK ||
        strcmp(type, "application/json") || req->content_len <= 0 || req->content_len > 256)
        return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Invalid JSON request");
    char body[257] = {0};
    int offset = 0;
    while (offset < req->content_len) {
        int got = httpd_req_recv(req, body + offset, req->content_len - offset);
        if (got <= 0) return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Incomplete request");
        offset += got;
    }
    cJSON *j = cJSON_Parse(body);
    char next[64], confirmation[64];
    bool ok = cJSON_IsObject(j) && string_field(j, "new_key", next, sizeof(next)) &&
        string_field(j, "confirm_key", confirmation, sizeof(confirmation)) &&
        !strcmp(next, confirmation);
    cJSON_Delete(j);
    if (!ok) return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Passwords must match and contain 8-63 characters");
    if (!strcmp(next, settings_access_key()))
        return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Choose a different key");
    esp_err_t saved = settings_save_access_key(next);
    if (saved == ESP_ERR_INVALID_ARG)
        return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Use 8-63 printable ASCII characters, without leading or trailing spaces");
    if (saved != ESP_OK) return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Could not save key");
    reboot_pending = true;
    esp_err_t result = httpd_resp_sendstr(req, "Key saved. Restarting in two seconds. Use the new key after restart.");
    if (xTaskCreate(restart_task, "restart", 2048, NULL, 2, NULL) != pdPASS)
        esp_restart(); // A persisted key must become active before another change is accepted.
    return result;
}

static esp_err_t change_device_name(httpd_req_t *req)
{
    headers(req);
    if (!authorized(req)) return ESP_OK;
    char type[48];
    if (httpd_req_get_hdr_value_str(req, "Content-Type", type, sizeof(type)) != ESP_OK || strcmp(type, "application/json"))
        return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "JSON required");
    if (reboot_pending || req->content_len <= 0 || req->content_len > 128)
        return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Invalid name request or reboot pending");
    char body[129] = {0}, name[DEVICE_NAME_SIZE];
    int offset = 0;
    while (offset < req->content_len) {
        int got = httpd_req_recv(req, body+offset, req->content_len-offset);
        if (got <= 0) return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Incomplete request");
        offset += got;
    }
    cJSON *j = cJSON_Parse(body);
    bool ok = cJSON_IsObject(j) && string_field(j, "device_name", name, sizeof(name)) && device_name_valid(name);
    cJSON_Delete(j);
    if (!ok) return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST,
        "Use 1-32 ASCII letters, numbers or hyphens; start with a letter and end with a letter or number. No domain suffix.");
    if (settings_save_device_name(name) != ESP_OK)
        return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Could not save device name");
    reboot_pending = true;
    esp_err_t result = httpd_resp_sendstr(req, "Device name saved. Restarting in two seconds; reconnect using its IP or new name.");
    if (xTaskCreate(restart_task, "restart", 2048, NULL, 2, NULL) != pdPASS) esp_restart();
    return result;
}

static esp_err_t save_settings(httpd_req_t *req)
{
    headers(req);
    if (!authorized(req)) return ESP_OK;
    if (reboot_pending) return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Reboot already pending");
    char type[48];
    if (httpd_req_get_hdr_value_str(req, "Content-Type", type, sizeof(type)) != ESP_OK ||
        strcmp(type, "application/json")) return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "JSON required");
    if (req->content_len <= 0 || req->content_len > 2048)
        return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Invalid request size");
    char *body = calloc(1, req->content_len + 1);
    if (!body) return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Out of memory");
    int offset = 0;
    while (offset < req->content_len) {
        int got = httpd_req_recv(req, body+offset, req->content_len-offset);
        if (got <= 0) { free(body); return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Incomplete request"); }
        offset += got;
    }
    cJSON *j = cJSON_Parse(body);
    free(body);
    if (!cJSON_IsObject(j)) { cJSON_Delete(j); return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "Invalid JSON"); }
    bridge_settings_t next = bridge_settings;
    char password[64];
    bool ok = string_field(j, "ssid", next.ssid, sizeof(next.ssid)) &&
        string_field(j, "password", password, sizeof(password)) &&
        string_field(j, "primary_ip", next.primary_ip, sizeof(next.primary_ip)) &&
        string_field(j, "secondary_ip", next.secondary_ip, sizeof(next.secondary_ip)) &&
        int_field(j, "band", &next.band) && int_field(j, "baud", &next.baud) &&
        int_field(j, "local_port", &next.local_port) && int_field(j, "primary_port", &next.primary_port) &&
        int_field(j, "secondary_port", &next.secondary_port);
    if (ok && password[0]) strlcpy(next.password, password, sizeof(next.password));
    bool next_auto_recovery = settings_auto_recovery();
    cJSON *auto_option = cJSON_GetObjectItemCaseSensitive(j, "auto_recovery");
    if (auto_option) {
        if (!cJSON_IsBool(auto_option)) ok = false;
        else next_auto_recovery = cJSON_IsTrue(auto_option);
    }
    cJSON_Delete(j);
    const char *error = ok ? settings_validate(&next) : "Missing or invalid field";
    if (!error) error=network_policy_validate(&network_policy,&next);
    if (error) return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, error);
    // Settings apply only on reboot; transport tasks keep an immutable active configuration.
    if (settings_save(&next, next_auto_recovery) != ESP_OK)
        return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Could not save settings");
    reboot_pending = true;
    esp_err_t result = httpd_resp_sendstr(req, "Saved. Bridge restarting in two seconds.");
    if (xTaskCreate(restart_task, "restart", 2048, NULL, 2, NULL) != pdPASS) {
        reboot_pending = false;
        // Persisted settings are still valid and apply on the next manual reset.
    }
    return result;
}

static esp_err_t pair_gateway(httpd_req_t *req)
{
    headers(req);
    if(!authorized(req)) return ESP_OK;
    if(reboot_pending || req->content_len<=0 || req->content_len>128) return httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"Invalid pairing request");
    char buffer[129]={0};int offset=0;
    while(offset<req->content_len) {int got=httpd_req_recv(req,buffer+offset,req->content_len-offset);if(got<=0)return httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"Incomplete pairing request");offset+=got;}
    cJSON *j=cJSON_Parse(buffer);cJSON *value=cJSON_GetObjectItemCaseSensitive(j,"enabled");char id[33];
    bool ok=cJSON_IsBool(value) && string_field(j,"gateway",id,sizeof(id));bool enable=cJSON_IsTrue(value);
    cJSON_Delete(j);
    if(!ok || discovery_save(enable,id)!=ESP_OK) return httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"Pairing could not be saved");
    reboot_pending=true;esp_err_t result=httpd_resp_sendstr(req,"Gateway pairing saved. Module restarting.");
    if(xTaskCreate(restart_task,"restart",2048,NULL,2,NULL)!=pdPASS)esp_restart();
    return result;
}

static bool management_authorized(httpd_req_t *req,bool writing)
{
    headers(req);
    if (!authorized(req)) return false;
    if (writing && reboot_pending) { httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"Reboot already pending"); return false; }
    return true;
}
static void schedule_restart(bool restart)
{
    if (!restart) return;
    reboot_pending=true;
    if (xTaskCreate(restart_task,"restart",2048,NULL,2,NULL)!=pdPASS) esp_restart();
}
static esp_err_t get_notes(httpd_req_t *req) { return management_authorized(req,false)?notes_get(req):ESP_OK; }
static esp_err_t save_notes(httpd_req_t *req) { return management_authorized(req,true)?notes_save(req):ESP_OK; }
static esp_err_t identify_device(httpd_req_t *req)
{
    if (!management_authorized(req,true)) return ESP_OK;
    if (req->content_len) return httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"Empty body required");
    bridge_identify(20);
    return httpd_resp_sendstr(req,"Identify LED blinking rapidly for 20 seconds. Telemetry remains active.");
}
static esp_err_t reboot_flight_controller(httpd_req_t *req)
{
    if (!management_authorized(req,true)) return ESP_OK;
    char body[65]={0}, type[48];
    if (req->content_len<=0 || req->content_len>64 ||
        httpd_req_get_hdr_value_str(req,"Content-Type",type,sizeof(type))!=ESP_OK || strcmp(type,"application/json"))
        return httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"Expected JSON with system_id.");
    int used=0;
    while (used<req->content_len) {
        int n=httpd_req_recv(req,body+used,req->content_len-used);
        if (n<=0) return httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"Incomplete request.");
        used+=n;
    }
    cJSON *j=cJSON_ParseWithLengthOpts(body,used+1,NULL,true);
    int target=0;
    bool valid=j && cJSON_IsObject(j) && cJSON_GetArraySize(j)==1 &&
        int_field(j,"system_id",&target) && target>=1 && target<=255;
    cJSON_Delete(j);
    if (!valid || memchr(body,0,used)) return httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"Invalid system_id.");
    const char *error=bridge_fc_reboot(target);
    if (error) { httpd_resp_set_status(req,"409 Conflict"); return httpd_resp_sendstr(req,error); }
    return httpd_resp_sendstr(req,"Reboot command sent once. Watch flight-controller status for acknowledgement and recovery.");
}
static esp_err_t get_network(httpd_req_t *req) { return management_authorized(req,false)?management_network_get(req):ESP_OK; }
static esp_err_t save_network(httpd_req_t *req)
{
    if (!management_authorized(req,true)) return ESP_OK;
    bool restart=false;
    esp_err_t result=management_network_save(req,&restart); schedule_restart(restart); return result;
}
static esp_err_t get_backup(httpd_req_t *req) { return management_authorized(req,false)?management_backup(req):ESP_OK; }
static esp_err_t restore_backup(httpd_req_t *req)
{
    if (!management_authorized(req,true)) return ESP_OK;
    bool restart=false;
    esp_err_t result=management_restore(req,&restart); schedule_restart(restart); return result;
}

void settings_web_start(void)
{
    httpd_config_t config = HTTPD_DEFAULT_CONFIG();
    config.stack_size = 8192;
    config.max_open_sockets = 3;
    config.max_uri_handlers = 20;
    config.lru_purge_enable = true;
    config.recv_wait_timeout = 3;
    httpd_handle_t server;
    ESP_ERROR_CHECK(httpd_start(&server, &config));
    const httpd_uri_t routes[] = {
        {.uri="/api/notes", .method=HTTP_GET, .handler=get_notes},
        {.uri="/api/notes", .method=HTTP_POST, .handler=save_notes},
        {.uri="/api/identify", .method=HTTP_POST, .handler=identify_device},
        {.uri="/api/network-policy", .method=HTTP_GET, .handler=get_network},
        {.uri="/api/network-policy", .method=HTTP_POST, .handler=save_network},
        {.uri="/api/backup", .method=HTTP_GET, .handler=get_backup},
        {.uri="/api/restore", .method=HTTP_POST, .handler=restore_backup},
        {.uri="/", .method=HTTP_GET, .handler=index_page},
        {.uri="/api/identity", .method=HTTP_GET, .handler=get_identity},
        {.uri="/api/name", .method=HTTP_POST, .handler=change_device_name},
        {.uri="/api/settings", .method=HTTP_GET, .handler=get_settings},
        {.uri="/api/status", .method=HTTP_GET, .handler=get_status},
        {.uri="/api/settings", .method=HTTP_POST, .handler=save_settings},
        {.uri="/api/access-key", .method=HTTP_POST, .handler=change_access_key},
        {.uri="/api/firmware", .method=HTTP_POST, .handler=upload_firmware},
        {.uri="/api/gateway", .method=HTTP_POST, .handler=pair_gateway},
        {.uri="/api/fc/reboot", .method=HTTP_POST, .handler=reboot_flight_controller},
        {.uri="/api/reboot", .method=HTTP_POST, .handler=reboot_module},
    };
    for (size_t i = 0; i < sizeof(routes)/sizeof(routes[0]); i++)
        ESP_ERROR_CHECK(httpd_register_uri_handler(server, &routes[i]));
}
