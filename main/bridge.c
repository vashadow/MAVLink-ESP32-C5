#include "ota.h"
#include "fc_control.h"
#include "freertos/semphr.h"
#include "diagnostics.h"
#include "link_health.h"
#include "wifi_policy.h"
#include "notes.h"
#include "esp_timer.h"
#include "discovery.h"
#include "destinations.h"
#include <errno.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <stdatomic.h>
#include <stdio.h>
#include "settings.h"
#include "driver/gpio.h"
#include "driver/uart.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "lwip/inet.h"
#include "lwip/sockets.h"
#include "nvs_flash.h"
#include "mdns.h"

// Forwarded transport stays unchanged. Explicit maintenance requests may originate a reboot command.
#define FC_UART UART_NUM_1
#define FC_TX 11
#define FC_RX 12
#define USER_LED GPIO_NUM_27
#define WIFI_READY BIT0
#define UART_ACTIVITY BIT1
static EventGroupHandle_t bridge_events;
static const char *TAG = "bridge";
static int udp_socket;
static SemaphoreHandle_t fc_lock;
static fc_control_t fc;
static atomic_bool recovery, management_paused;
static atomic_uint identify_until_ms, wifi_profile, wifi_profile_switches, roam_scans, roam_attempts, roam_scan_errors;
void bridge_identify(unsigned seconds) { atomic_store(&identify_until_ms, (uint32_t)(esp_timer_get_time()/1000)+seconds*1000); }
void bridge_network_pause(bool paused) { atomic_store(&management_paused,paused); }
static atomic_uint uart_rx_bytes, uart_tx_bytes, udp_rx_packets, udp_tx_packets, udp_tx_errors;
static QueueHandle_t uart_events;
static atomic_uint wifi_disconnects, wifi_connections, wifi_last_disconnect_reason;
static atomic_uint uart_frame_errors, uart_parity_errors, uart_fifo_overflows, uart_buffer_full, uart_breaks, uart_tx_errors;
static atomic_uint udp_rx_errors, udp_oversized_drops, udp_rejected_host_drops, udp_no_destination_drops;
static atomic_uint last_activity_ms[4];
static atomic_bool activity_seen[4];
static portMUX_TYPE rate_lock = portMUX_INITIALIZER_UNLOCKED;
static double rates[4];
static uint32_t rate_window_ms;

static uint32_t now_ms(void) { return (uint32_t)(esp_timer_get_time() / 1000); }
static void activity(unsigned index)
{
    atomic_store(&last_activity_ms[index], now_ms());
    atomic_store(&activity_seen[index], true);
}

void bridge_link_status(cJSON *j)
{
#define COUNTER(field) cJSON_AddNumberToObject(j, #field, atomic_load(&field))
    COUNTER(wifi_disconnects); COUNTER(wifi_connections); COUNTER(wifi_last_disconnect_reason);
    cJSON_AddNumberToObject(j,"management_api_version",1);
    COUNTER(wifi_profile_switches); COUNTER(roam_scans); COUNTER(roam_attempts); COUNTER(roam_scan_errors);
    cJSON_AddStringToObject(j,"wifi_profile",atomic_load(&wifi_profile)?"backup":"primary");
    cJSON_AddStringToObject(j,"wifi_ssid",atomic_load(&wifi_profile)?network_policy.backup_ssid:bridge_settings.ssid);
    cJSON_AddBoolToObject(j,"roaming_enabled",network_policy.roaming);
    cJSON_AddBoolToObject(j,"identify_active", (int32_t)(atomic_load(&identify_until_ms)-now_ms())>0 && atomic_load(&identify_until_ms)!=0);
    cJSON_AddBoolToObject(j,"backup_wifi_configured",network_policy.backup_ssid[0]!=0);
    COUNTER(uart_frame_errors); COUNTER(uart_parity_errors); COUNTER(uart_fifo_overflows);
    COUNTER(uart_buffer_full); COUNTER(uart_breaks); COUNTER(uart_tx_errors);
    COUNTER(udp_rx_errors); COUNTER(udp_oversized_drops); COUNTER(udp_rejected_host_drops); COUNTER(udp_no_destination_drops);
#undef COUNTER
    const char *rate_names[] = {"uart_rx_bytes_per_second", "uart_tx_bytes_per_second", "udp_rx_packets_per_second", "udp_tx_packets_per_second"};
    const char *age_names[] = {"uart_rx_age_ms", "uart_tx_age_ms", "udp_rx_age_ms", "udp_tx_age_ms"};
    double snapshot[4];
    uint32_t window;
    portENTER_CRITICAL(&rate_lock);
    memcpy(snapshot, rates, sizeof(snapshot));
    window = rate_window_ms;
    portEXIT_CRITICAL(&rate_lock);
    cJSON_AddNumberToObject(j, "rate_window_ms", window);
    for (unsigned i = 0; i < 4; i++) {
        if (window) cJSON_AddNumberToObject(j, rate_names[i], snapshot[i]);
        // -1 means no activity since this boot. Ages use wrapping uptime millis.
        double age = -1;
        if (atomic_load(&activity_seen[i])) { uint32_t last = atomic_load(&last_activity_ms[i]); age = (uint32_t)(now_ms() - last); }
        cJSON_AddNumberToObject(j, age_names[i], age);
    }
}

void bridge_fc_status(cJSON *j)
{
    xSemaphoreTake(fc_lock,portMAX_DELAY);
    uint32_t now=now_ms();
    const char *blocked=fc_blocked(&fc,now);
    cJSON_AddNumberToObject(j,"fc_system_id",fc.system);
    cJSON_AddNumberToObject(j,"fc_component_id",fc.component);
    cJSON_AddNumberToObject(j,"fc_heartbeat_age_ms",fc.seen?(double)(uint32_t)(now-fc.heartbeat_at):-1);
    cJSON_AddBoolToObject(j,"fc_armed",fc.armed);
    cJSON_AddBoolToObject(j,"fc_reboot_allowed",!blocked && !atomic_load(&management_paused));
    cJSON_AddBoolToObject(j,"fc_reboot_pending",fc.active);
    cJSON_AddStringToObject(j,"fc_reboot_blocked",atomic_load(&management_paused)?"Firmware update in progress.":blocked?blocked:"");
    cJSON_AddStringToObject(j,"fc_reboot_status",fc.result?fc.result:"No reboot requested.");
    if (fc.ack_seen) cJSON_AddNumberToObject(j,"fc_reboot_ack",fc.ack);
    xSemaphoreGive(fc_lock);
}
const char *bridge_fc_reboot(unsigned target)
{
    xSemaphoreTake(fc_lock,portMAX_DELAY);
    const char *error=atomic_load(&management_paused)?"Firmware update in progress.":fc_blocked(&fc,now_ms());
    if (!error && target!=fc.system) error="Flight-controller identity changed. Refresh status and confirm again.";
    if (!error) {
        uint8_t packet[41];
        size_t size=fc_reboot(&fc,target,now_ms(),packet);
        int written=size?uart_write_bytes(FC_UART,packet,size):0;
        if (written>0) { atomic_fetch_add(&uart_tx_bytes,written); activity(1); }
        if (written!=(int)size || !size) {
            atomic_fetch_add(&uart_tx_errors,1); fc.active=false;
            fc.result="UART write failed; reboot outcome unknown. No retry was sent."; error=fc.result;
        }
    }
    xSemaphoreGive(fc_lock);
    return error;
}

static void link_sampler(void *arg)
{
    uint32_t previous[4] = {0};
    uint32_t sampled = now_ms();
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(1000));
        uint32_t current[] = {atomic_load(&uart_rx_bytes), atomic_load(&uart_tx_bytes), atomic_load(&udp_rx_packets), atomic_load(&udp_tx_packets)};
        uint32_t now = now_ms(), elapsed = now - sampled;
        double next[4];
        for (unsigned i = 0; i < 4; i++) next[i] = link_rate(current[i], previous[i], elapsed);
        portENTER_CRITICAL(&rate_lock);
        memcpy(rates, next, sizeof(rates));
        rate_window_ms = elapsed;
        portEXIT_CRITICAL(&rate_lock);
        memcpy(previous, current, sizeof(previous));
        sampled = now;
    }
}

static void uart_event_monitor(void *arg)
{
    uart_event_t event;
    for (;;) {
        if (xQueueReceive(uart_events, &event, portMAX_DELAY) != pdTRUE) continue;
        switch (event.type) {
        case UART_FRAME_ERR: atomic_fetch_add(&uart_frame_errors, 1); break;
        case UART_PARITY_ERR: atomic_fetch_add(&uart_parity_errors, 1); break;
        case UART_FIFO_OVF: atomic_fetch_add(&uart_fifo_overflows, 1); break;
        case UART_BUFFER_FULL: atomic_fetch_add(&uart_buffer_full, 1); break;
        case UART_BREAK: atomic_fetch_add(&uart_breaks, 1); break;
        default: break;
        }
        // Observe only: the data task owns reading; never flush traffic here.
    }
}

bool bridge_in_recovery(void) { return atomic_load(&recovery); }

void bridge_get_stats(bridge_stats_t *s)
{
    s->uart_rx = atomic_load(&uart_rx_bytes);
    s->uart_tx = atomic_load(&uart_tx_bytes);
    s->udp_rx = atomic_load(&udp_rx_packets);
    s->udp_tx = atomic_load(&udp_tx_packets);
    s->udp_tx_errors = atomic_load(&udp_tx_errors);
}

static void wifi_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        atomic_fetch_add(&wifi_disconnects, 1);
        atomic_store(&wifi_last_disconnect_reason, ((wifi_event_sta_disconnected_t *)data)->reason);
        destinations_connection(false);
        discovery_reset();
        xEventGroupClearBits(bridge_events, WIFI_READY | UART_ACTIVITY);
    }
    if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        if (!(xEventGroupGetBits(bridge_events) & WIFI_READY)) atomic_fetch_add(&wifi_connections, 1);
        destinations_connection(true);
        xEventGroupSetBits(bridge_events, WIFI_READY);
        const ip_event_got_ip_t *event = data;
        ESP_LOGI(TAG, "Address: " IPSTR, IP2STR(&event->ip_info.ip));
    }
}

static void start_recovery(void)
{
    atomic_store(&recovery, true);
    destinations_connection(false);
    xEventGroupClearBits(bridge_events, WIFI_READY | UART_ACTIVITY);
    esp_wifi_disconnect();
    ESP_ERROR_CHECK(esp_wifi_set_band_mode(WIFI_BAND_MODE_2G_ONLY));
    ESP_ERROR_CHECK(esp_wifi_stop());
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_AP));
    uint8_t mac[6];
    ESP_ERROR_CHECK(esp_wifi_get_mac(WIFI_IF_STA, mac));
    wifi_config_t ap = {0};
    snprintf((char *)ap.ap.ssid, sizeof(ap.ap.ssid), "MAVBridge-%02X%02X%02X", mac[3], mac[4], mac[5]);
    ap.ap.ssid_len = strlen((char *)ap.ap.ssid);
    strlcpy((char *)ap.ap.password, settings_access_key(), sizeof(ap.ap.password));
    ap.ap.authmode = WIFI_AUTH_WPA2_PSK;
    ap.ap.channel = 1;
    ap.ap.max_connection = 2;
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_AP, &ap));
    ESP_ERROR_CHECK(esp_wifi_start());
    ESP_LOGW(TAG, "Recovery Wi-Fi: %s; open http://192.168.4.1 (device key is the Wi-Fi password)", ap.ap.ssid);
}

static esp_err_t configure_profile(unsigned profile,const uint8_t *bssid)
{
    wifi_config_t config={0};
    const char *ssid=profile?network_policy.backup_ssid:bridge_settings.ssid;
    memcpy(config.sta.ssid,ssid,strlen(ssid));
    strlcpy((char *)config.sta.password,profile?network_policy.backup_password:bridge_settings.password,sizeof(config.sta.password));
    config.sta.threshold.authmode=WIFI_AUTH_WPA2_PSK;
    config.sta.scan_method=WIFI_ALL_CHANNEL_SCAN;
    config.sta.sort_method=WIFI_CONNECT_AP_BY_SIGNAL;
    if (bssid) { config.sta.bssid_set=true; memcpy(config.sta.bssid,bssid,6); }
    int band=profile?network_policy.backup_band:bridge_settings.band;
    esp_err_t result=esp_wifi_set_band_mode(band==5?WIFI_BAND_MODE_5G_ONLY:band==2?WIFI_BAND_MODE_2G_ONLY:WIFI_BAND_MODE_AUTO);
    if (result==ESP_OK) result=esp_wifi_set_config(WIFI_IF_STA,&config);
    return result;
}

static bool roaming_candidate(roam_candidate_t *tracker,uint8_t target[6])
{
    wifi_ap_record_t current,after;
    if (esp_wifi_sta_get_ap_info(&current)!=ESP_OK || current.rssi>network_policy.roam_threshold) return false;
    wifi_scan_config_t scan={.ssid=current.ssid,.scan_type=WIFI_SCAN_TYPE_ACTIVE,
        .scan_time.active={.min=10,.max=40},.home_chan_dwell_time=100};
    atomic_fetch_add(&roam_scans,1);
    if (esp_wifi_scan_start(&scan,true)!=ESP_OK) { atomic_fetch_add(&roam_scan_errors,1); return false; }
    uint16_t count=32;
    wifi_ap_record_t *records=calloc(count,sizeof(*records));
    if (!records) { esp_wifi_clear_ap_list(); atomic_fetch_add(&roam_scan_errors,1); return false; }
    esp_err_t result=esp_wifi_scan_get_ap_records(&count,records);
    if (result!=ESP_OK) { free(records); esp_wifi_clear_ap_list(); atomic_fetch_add(&roam_scan_errors,1); return false; }
    int best=-1;
    if (esp_wifi_sta_get_ap_info(&after)==ESP_OK && !memcmp(after.bssid,current.bssid,6)) {
        for (unsigned i=0;i<count;i++) {
            if (strcmp((char *)records[i].ssid,(char *)current.ssid) || !memcmp(records[i].bssid,current.bssid,6) ||
                records[i].authmode!=current.authmode ||
                !wifi_roam_better(after.rssi,records[i].rssi,network_policy.roam_threshold,network_policy.roam_gain)) continue;
            if (best<0 || records[i].rssi>records[best].rssi) best=i;
        }
    }
    bool confirmed=false;
    if (best>=0) { memcpy(target,records[best].bssid,6); confirmed=wifi_roam_confirm(tracker,target); }
    else tracker->observations=0;
    free(records);
    return confirmed;
}

static void network_manager(void *arg)
{
    uint32_t disconnected_at=now_ms(), retry_at=disconnected_at, profile_at=disconnected_at;
    uint32_t held_at=0, weak_at=0, scan_at=0, pinned_at=0;
    bool holding=false, weak=false, pinned=false;
    roam_candidate_t candidate={0};
    for (;;) {
        uint32_t now=now_ms();
        bool ready=(xEventGroupGetBits(bridge_events)&WIFI_READY)!=0;
        if (ready) { disconnected_at=now; profile_at=now; }
        if (!gpio_get_level(GPIO_NUM_28)) { if (!holding) { holding=true; held_at=now; } }
        else holding=false;
        if (!bridge_in_recovery()) {
            unsigned recovery_ms=network_policy.backup_ssid[0]?45000:30000;
            if (!bridge_settings.ssid[0] || (settings_auto_recovery() && !ready && now-disconnected_at>=recovery_ms) ||
                (holding && now-held_at>=3000)) start_recovery();
            else if (!ready) {
                weak=false; candidate.observations=0;
                if (pinned && now-pinned_at>=10000) {
                    esp_wifi_disconnect(); configure_profile(atomic_load(&wifi_profile),NULL); pinned=false;
                }
                if (network_policy.backup_ssid[0] && now-profile_at>=20000) {
                    esp_wifi_disconnect();
                    unsigned next=1-atomic_load(&wifi_profile);
                    if (configure_profile(next,NULL)==ESP_OK) {
                        atomic_store(&wifi_profile,next); atomic_fetch_add(&wifi_profile_switches,1);
                    }
                    profile_at=now; pinned=false;
                }
                if (now-retry_at>=3000) {
                    esp_err_t result=esp_wifi_connect();
                    if (result!=ESP_OK) ESP_LOGW(TAG,"Connect: %s",esp_err_to_name(result));
                    retry_at=now;
                }
            } else if (network_policy.roaming && !atomic_load(&management_paused) && !bridge_ota_pending_verification()) {
                wifi_ap_record_t ap;
                if (esp_wifi_sta_get_ap_info(&ap)==ESP_OK && ap.rssi<=network_policy.roam_threshold) {
                    if (!weak) { weak=true; weak_at=now; }
                    if (now-weak_at>=10000 && now-scan_at>=60000) {
                        uint8_t target[6]; scan_at=now;
                        if (roaming_candidate(&candidate,target) && !bridge_in_recovery() &&
                            !atomic_load(&management_paused) && (xEventGroupGetBits(bridge_events)&WIFI_READY)) {
                            esp_wifi_disconnect();
                            if (configure_profile(atomic_load(&wifi_profile),target)==ESP_OK) {
                                pinned=true; pinned_at=now_ms(); atomic_fetch_add(&roam_attempts,1);
                                esp_wifi_connect(); retry_at=now_ms();
                            }
                            candidate.observations=0;
                        }
                    }
                } else { weak=false; candidate.observations=0; }
            }
        }
        vTaskDelay(pdMS_TO_TICKS(100));
    }
}

static void status_led(void *arg)
{
    ESP_LOGI(TAG, "LED: slow blink=connecting, single pulse=Wi-Fi ready, double pulse=UART activity");
    for (;;) {
        EventBits_t bits = xEventGroupGetBits(bridge_events);
        uint32_t until=atomic_load(&identify_until_ms);
        if (until && (int32_t)(until-now_ms())>0) {
            gpio_set_level(USER_LED,0); vTaskDelay(pdMS_TO_TICKS(70));
            gpio_set_level(USER_LED,1); vTaskDelay(pdMS_TO_TICKS(70));
            continue;
        }
        if (bridge_in_recovery()) {
            for (int i = 0; i < 3; i++) {
                gpio_set_level(USER_LED, 0);
                vTaskDelay(pdMS_TO_TICKS(100));
                gpio_set_level(USER_LED, 1);
                vTaskDelay(pdMS_TO_TICKS(150));
            }
            vTaskDelay(pdMS_TO_TICKS(1250));
            continue;
        }
        if (!(bits & WIFI_READY)) {
            gpio_set_level(USER_LED, 0); // XIAO C5 user LED is active low.
            vTaskDelay(pdMS_TO_TICKS(500));
            gpio_set_level(USER_LED, 1);
            vTaskDelay(pdMS_TO_TICKS(500));
            continue;
        }
        bits = xEventGroupClearBits(bridge_events, UART_ACTIVITY);
        gpio_set_level(USER_LED, 0);
        vTaskDelay(pdMS_TO_TICKS(100));
        gpio_set_level(USER_LED, 1);
        vTaskDelay(pdMS_TO_TICKS(150));
        if (bits & UART_ACTIVITY) gpio_set_level(USER_LED, 0);
        vTaskDelay(pdMS_TO_TICKS(100));
        gpio_set_level(USER_LED, 1);
        vTaskDelay(pdMS_TO_TICKS(1650));
    }
}

static void report_status(void *arg)
{
    for (;;) {
        wifi_ap_record_t ap;
        esp_netif_ip_info_t ip = {0};
        esp_netif_t *netif = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
        if (netif) esp_netif_get_ip_info(netif, &ip);
        if (!bridge_in_recovery() && esp_wifi_sta_get_ap_info(&ap) == ESP_OK) {
            ESP_LOGI(TAG, "Connected: IP=" IPSTR " channel=%u RSSI=%d dBm UDP=%d",
                     IP2STR(&ip.ip), ap.primary, ap.rssi, bridge_settings.local_port);
        } else {
            ESP_LOGI(TAG, "Waiting for router connection");
        }
        vTaskDelay(pdMS_TO_TICKS(5000));
    }
}

static void usb_console(void *arg)
{
    char command[16] = {0};
    size_t used = 0;
    for (;;) {
        int c = getchar();
        if (c == EOF) { clearerr(stdin); vTaskDelay(pdMS_TO_TICKS(100)); continue; }
        if (c == '\n' || c == '\r') {
            command[used] = 0;
            if (!strcmp(command, "key")) {
                printf("BRIDGE_ACCESS_KEY=%s\n", settings_access_key());
                fflush(stdout);
            }
            used = 0;
        } else if (used < sizeof(command)-1) command[used++] = (char)c;
        else used = 0;
    }
}

static void uart_to_udp(void *arg)
{
    uint8_t buffer[1024];
    for (;;) {
        int count = uart_read_bytes(FC_UART, buffer, sizeof(buffer), pdMS_TO_TICKS(10));
        if (count <= 0) continue;
        xSemaphoreTake(fc_lock,portMAX_DELAY);
        fc_observe(&fc,buffer,count,now_ms());
        xSemaphoreGive(fc_lock);
        atomic_fetch_add(&uart_rx_bytes, count);
        activity(0);
        xEventGroupSetBits(bridge_events, UART_ACTIVITY);
        struct sockaddr_in discovered;
        bool paired = discovery_destination(&discovered);
        struct sockaddr_in destinations[2];
        int destination_count = destinations_snapshot(destinations);
        int targets = paired ? 1 : destination_count;
        if (!targets) atomic_fetch_add(&udp_no_destination_drops, 1);
        for (int i = 0; i < targets; i++) {
            const struct sockaddr_in *target = paired ? &discovered : &destinations[i];
            int sent = sendto(udp_socket, buffer, count, 0,
                              (const struct sockaddr *)target, sizeof(*target));
            if (sent != count) {
                atomic_fetch_add(&udp_tx_errors, 1);
            } else { atomic_fetch_add(&udp_tx_packets, 1); activity(3); }
        }
    }
}

static void udp_to_uart(void *arg)
{
    // One extra byte detects truncation without forwarding a partial datagram.
    uint8_t buffer[2049];
    for (;;) {
        struct sockaddr_in source;
        socklen_t length = sizeof(source);
        int count = recvfrom(udp_socket, buffer, sizeof(buffer), 0,
                             (struct sockaddr *)&source, &length);
        if (count < 0) {
            atomic_fetch_add(&udp_rx_errors, 1);
            ESP_LOGW(TAG, "UDP RX: errno=%d", errno);
            vTaskDelay(pdMS_TO_TICKS(100));
            continue;
        }
        atomic_fetch_add(&udp_rx_packets, 1);
        activity(2);
        if (count > 2048) {
            atomic_fetch_add(&udp_oversized_drops, 1);
            ESP_LOGW(TAG, "Oversized UDP datagram dropped");
            continue;
        }
        // Allow configured GCS hosts only. Their source ports may differ from
        // their listening ports. This is an allowlist, not authentication.
        bool allowed = false;
        struct sockaddr_in discovered;
        struct sockaddr_in destinations[2];
        int destination_count = destinations_snapshot(destinations);
        if(discovery_destination(&discovered)) allowed=source.sin_addr.s_addr==discovered.sin_addr.s_addr;
        else for (int i = 0; i < destination_count; i++) {
            if (source.sin_addr.s_addr == destinations[i].sin_addr.s_addr) allowed = true;
        }
        if (!allowed) atomic_fetch_add(&udp_rejected_host_drops, 1);
        if (allowed && count > 0) {
            xSemaphoreTake(fc_lock,portMAX_DELAY);
            fc_uplink(&fc,buffer,count);
            int written = uart_write_bytes(FC_UART, buffer, count);
            xSemaphoreGive(fc_lock);
            if (written > 0) { atomic_fetch_add(&uart_tx_bytes, written); activity(1); }
            if (written != count) { atomic_fetch_add(&uart_tx_errors, 1); ESP_LOGW(TAG, "UART TX incomplete"); }
        }
    }
}

void app_main(void)
{
    fc_lock=xSemaphoreCreateMutex();
    configASSERT(fc_lock);
    bridge_events = xEventGroupCreate();
    configASSERT(bridge_events);
    gpio_config_t led = {
        .pin_bit_mask = 1ULL << USER_LED,
        .mode = GPIO_MODE_OUTPUT,
    };
    ESP_ERROR_CHECK(gpio_set_level(USER_LED, 1));
    ESP_ERROR_CHECK(gpio_config(&led));
    configASSERT(xTaskCreate(status_led, "status_led", 2048, NULL, 1, NULL) == pdPASS);
    esp_err_t result = nvs_flash_init();
    if (result == ESP_ERR_NVS_NO_FREE_PAGES || result == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        result = nvs_flash_init();
    }
    ESP_ERROR_CHECK(result);
    diagnostics_init();
    settings_init();
    notes_init();
    discovery_init();
    gpio_config_t button = {.pin_bit_mask = 1ULL << 28, .mode = GPIO_MODE_INPUT, .pull_up_en = GPIO_PULLUP_ENABLE};
    ESP_ERROR_CHECK(gpio_config(&button));
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_t *sta_netif = esp_netif_create_default_wifi_sta();
    esp_netif_t *ap_netif = esp_netif_create_default_wifi_ap();
    ESP_ERROR_CHECK(esp_netif_set_hostname(sta_netif, settings_hostname()));
    ESP_ERROR_CHECK(esp_netif_set_hostname(ap_netif, settings_hostname()));
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init));
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_event, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event, NULL));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    wifi_config_t wifi = {0};
    memcpy(wifi.sta.ssid,bridge_settings.ssid,strlen(bridge_settings.ssid));
    strlcpy((char *)wifi.sta.password, bridge_settings.password, sizeof(wifi.sta.password));
    wifi.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;
    // On connection, consider all matching APs in the configured band rather than
    // stopping at the first match. This does not trigger scans/roaming while linked.
    wifi.sta.scan_method = WIFI_ALL_CHANNEL_SCAN;
    wifi.sta.sort_method = WIFI_CONNECT_AP_BY_SIGNAL;
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    if (bridge_settings.ssid[0]) ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wifi));
    ESP_ERROR_CHECK(esp_wifi_start());
    wifi_band_mode_t band = bridge_settings.band == 5 ? WIFI_BAND_MODE_5G_ONLY :
                            bridge_settings.band == 2 ? WIFI_BAND_MODE_2G_ONLY : WIFI_BAND_MODE_AUTO;
    ESP_ERROR_CHECK(esp_wifi_set_band_mode(band));
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));

    uart_config_t uart = {
        .baud_rate = bridge_settings.baud, .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE, .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE, .source_clk = UART_SCLK_DEFAULT,
    };
    ESP_ERROR_CHECK(uart_param_config(FC_UART, &uart));
    ESP_ERROR_CHECK(uart_set_pin(FC_UART, FC_TX, FC_RX, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE));
    ESP_ERROR_CHECK(uart_driver_install(FC_UART, 8192, 8192, 32, &uart_events, 0));
    configASSERT(xTaskCreate(uart_event_monitor, "uart_events", 2048, NULL, 6, NULL) == pdPASS);
    configASSERT(xTaskCreate(link_sampler, "link_sample", 3072, NULL, 2, NULL) == pdPASS);
    destinations_start();
    udp_socket = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    struct sockaddr_in local = {.sin_family = AF_INET,
        .sin_port = htons(bridge_settings.local_port), .sin_addr.s_addr = htonl(INADDR_ANY)};
    if (udp_socket < 0 || bind(udp_socket, (struct sockaddr *)&local, sizeof(local)) < 0) {
        ESP_LOGE(TAG, "Socket setup failed: errno=%d", errno);
        abort();
    }
    configASSERT(xTaskCreate(uart_to_udp, "uart_udp", 4096, NULL, 5, NULL) == pdPASS);
    configASSERT(xTaskCreate(udp_to_uart, "udp_uart", 4096, NULL, 5, NULL) == pdPASS);
    configASSERT(xTaskCreate(report_status, "status", 3072, NULL, 2, NULL) == pdPASS);
    settings_web_start();
    // Discovery is optional: an mDNS failure must not take telemetry offline.
    esp_err_t mdns_result = mdns_init();
    if (mdns_result == ESP_OK) mdns_result = mdns_hostname_set(settings_hostname());
    if (mdns_result == ESP_OK) mdns_result = mdns_instance_name_set(settings_device_name());
    if (mdns_result == ESP_OK) mdns_result = mdns_service_add(NULL, "_http", "_tcp", 80, NULL, 0);
    if (mdns_result == ESP_OK) {
        mdns_txt_item_t txt[]={{"device_name",settings_device_name()},{"api","1"}};
        mdns_service_add(NULL,"_mavbridge","_tcp",80,txt,2);
    }
    if (mdns_result != ESP_OK) ESP_LOGW(TAG, "mDNS unavailable: %s", esp_err_to_name(mdns_result));
    discovery_start();
    configASSERT(xTaskCreate(network_manager, "network", 4096, NULL, 3, NULL) == pdPASS);
    configASSERT(xTaskCreate(usb_console, "usb_console", 3072, NULL, 1, NULL) == pdPASS);
    bridge_ota_start_health_check();
}
