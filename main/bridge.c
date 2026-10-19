#include <errno.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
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

// Transparent transport: never decode, rewrite, or originate MAVLink frames.
#define FC_UART UART_NUM_1
#define FC_TX 11
#define FC_RX 12
#define USER_LED GPIO_NUM_27
#define WIFI_READY BIT0
#define UART_ACTIVITY BIT1
static EventGroupHandle_t bridge_events;
static const char *TAG = "bridge";
static int udp_socket;
static struct sockaddr_in destinations[2];
static int destination_count;

static void wifi_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        xEventGroupClearBits(bridge_events, WIFI_READY | UART_ACTIVITY);
    }
    if (base == WIFI_EVENT && (id == WIFI_EVENT_STA_START ||
                              id == WIFI_EVENT_STA_DISCONNECTED)) {
        // Retry with a bounded rate, including when the router was absent at boot.
        vTaskDelay(pdMS_TO_TICKS(1000));
        esp_err_t result = esp_wifi_connect();
        if (result != ESP_OK) ESP_LOGW(TAG, "Connect: %s", esp_err_to_name(result));
    }
    if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        xEventGroupSetBits(bridge_events, WIFI_READY);
        const ip_event_got_ip_t *event = data;
        ESP_LOGI(TAG, "Address: " IPSTR, IP2STR(&event->ip_info.ip));
    }
}

static void status_led(void *arg)
{
    ESP_LOGI(TAG, "LED: slow blink=connecting, single pulse=Wi-Fi ready, double pulse=UART activity");
    for (;;) {
        EventBits_t bits = xEventGroupGetBits(bridge_events);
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

static void add_destination(const char *ip, int port)
{
    if (!ip[0]) return;
    struct sockaddr_in *address = &destinations[destination_count];
    address->sin_family = AF_INET;
    address->sin_port = htons(port);
    if (inet_pton(AF_INET, ip, &address->sin_addr) != 1) {
        ESP_LOGE(TAG, "Invalid destination IPv4 address");
        abort();
    }
    destination_count++;
}

static void report_status(void *arg)
{
    for (;;) {
        wifi_ap_record_t ap;
        esp_netif_ip_info_t ip = {0};
        esp_netif_t *netif = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
        if (netif) esp_netif_get_ip_info(netif, &ip);
        if (esp_wifi_sta_get_ap_info(&ap) == ESP_OK) {
            ESP_LOGI(TAG, "Connected: IP=" IPSTR " channel=%u RSSI=%d dBm UDP=%d",
                     IP2STR(&ip.ip), ap.primary, ap.rssi, CONFIG_BRIDGE_LOCAL_PORT);
        } else {
            ESP_LOGI(TAG, "Waiting for router connection");
        }
        vTaskDelay(pdMS_TO_TICKS(5000));
    }
}

static void uart_to_udp(void *arg)
{
    uint8_t buffer[1024];
    for (;;) {
        int count = uart_read_bytes(FC_UART, buffer, sizeof(buffer), pdMS_TO_TICKS(10));
        if (count <= 0) continue;
        xEventGroupSetBits(bridge_events, UART_ACTIVITY);
        for (int i = 0; i < destination_count; i++) {
            int sent = sendto(udp_socket, buffer, count, 0,
                              (struct sockaddr *)&destinations[i], sizeof(destinations[i]));
            if (sent != count) ESP_LOGW(TAG, "UDP TX dropped: errno=%d", errno);
        }
    }
}

static void udp_to_uart(void *arg)
{
    uint8_t buffer[2048];
    for (;;) {
        struct sockaddr_in source;
        socklen_t length = sizeof(source);
        int count = recvfrom(udp_socket, buffer, sizeof(buffer), 0,
                             (struct sockaddr *)&source, &length);
        if (count < 0) {
            ESP_LOGW(TAG, "UDP RX: errno=%d", errno);
            vTaskDelay(pdMS_TO_TICKS(100));
            continue;
        }
        // Allow configured GCS hosts only. Their source ports may differ from
        // their listening ports. This is an allowlist, not authentication.
        bool allowed = false;
        for (int i = 0; i < destination_count; i++) {
            if (source.sin_addr.s_addr == destinations[i].sin_addr.s_addr) allowed = true;
        }
        if (allowed && count > 0) {
            int written = uart_write_bytes(FC_UART, buffer, count);
            if (written != count) ESP_LOGW(TAG, "UART TX incomplete");
        }
    }
}

void app_main(void)
{
    bridge_events = xEventGroupCreate();
    configASSERT(bridge_events);
    gpio_config_t led = {
        .pin_bit_mask = 1ULL << USER_LED,
        .mode = GPIO_MODE_OUTPUT,
    };
    ESP_ERROR_CHECK(gpio_set_level(USER_LED, 1));
    ESP_ERROR_CHECK(gpio_config(&led));
    configASSERT(xTaskCreate(status_led, "status_led", 2048, NULL, 1, NULL) == pdPASS);
    if (!CONFIG_BRIDGE_SSID[0]) {
        ESP_LOGE(TAG, "Set router credentials and GCS addresses with idf.py menuconfig");
        return;
    }
    esp_err_t result = nvs_flash_init();
    if (result == ESP_ERR_NVS_NO_FREE_PAGES || result == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        result = nvs_flash_init();
    }
    ESP_ERROR_CHECK(result);
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init));
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_event, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event, NULL));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    wifi_config_t wifi = {0};
    strlcpy((char *)wifi.sta.ssid, CONFIG_BRIDGE_SSID, sizeof(wifi.sta.ssid));
    strlcpy((char *)wifi.sta.password, CONFIG_BRIDGE_PASSWORD, sizeof(wifi.sta.password));
    wifi.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wifi));
    ESP_ERROR_CHECK(esp_wifi_start());
    wifi_band_mode_t band = CONFIG_BRIDGE_BAND == 5 ? WIFI_BAND_MODE_5G_ONLY :
                            CONFIG_BRIDGE_BAND == 2 ? WIFI_BAND_MODE_2G_ONLY : WIFI_BAND_MODE_AUTO;
    ESP_ERROR_CHECK(esp_wifi_set_band_mode(band));
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));

    uart_config_t uart = {
        .baud_rate = CONFIG_BRIDGE_BAUD, .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE, .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE, .source_clk = UART_SCLK_DEFAULT,
    };
    ESP_ERROR_CHECK(uart_param_config(FC_UART, &uart));
    ESP_ERROR_CHECK(uart_set_pin(FC_UART, FC_TX, FC_RX, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE));
    ESP_ERROR_CHECK(uart_driver_install(FC_UART, 8192, 8192, 0, NULL, 0));
    add_destination(CONFIG_BRIDGE_GCS_IP, CONFIG_BRIDGE_GCS_PORT);
    add_destination(CONFIG_BRIDGE_SECONDARY_IP, CONFIG_BRIDGE_SECONDARY_PORT);
    udp_socket = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    struct sockaddr_in local = {.sin_family = AF_INET,
        .sin_port = htons(CONFIG_BRIDGE_LOCAL_PORT), .sin_addr.s_addr = htonl(INADDR_ANY)};
    if (udp_socket < 0 || bind(udp_socket, (struct sockaddr *)&local, sizeof(local)) < 0) {
        ESP_LOGE(TAG, "Socket setup failed: errno=%d", errno);
        abort();
    }
    configASSERT(xTaskCreate(uart_to_udp, "uart_udp", 4096, NULL, 5, NULL) == pdPASS);
    configASSERT(xTaskCreate(udp_to_uart, "udp_uart", 4096, NULL, 5, NULL) == pdPASS);
    configASSERT(xTaskCreate(report_status, "status", 3072, NULL, 2, NULL) == pdPASS);
}
