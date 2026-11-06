#include "destinations.h"
#include "destination_host.h"
#include "settings.h"
#include <string.h>
#include "esp_log.h"
#include "esp_random.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/netdb.h"
#include "lwip/inet.h"

static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
static struct sockaddr_in endpoints[2];
static bool resolved[2], connected;
static unsigned epoch;

void destinations_connection(bool value)
{
    portENTER_CRITICAL(&mux);
    connected = value;
    epoch++;
    memset(resolved, 0, sizeof(resolved));
    // Numeric destinations are immediately available even if another name's DNS is slow.
    if (value) for (int i = 0; i < 2; i++) {
        const char *host = i ? bridge_settings.secondary_ip : bridge_settings.primary_ip;
        uint32_t ip;
        if (destination_ipv4(host, &ip) && destination_unicast(ip)) {
            endpoints[i] = (struct sockaddr_in){.sin_family = AF_INET,
                .sin_port = htons(i ? bridge_settings.secondary_port : bridge_settings.primary_port),
                .sin_addr.s_addr = htonl(ip)};
            resolved[i] = true;
        }
    }
    portEXIT_CRITICAL(&mux);
}

int destinations_snapshot(struct sockaddr_in out[2])
{
    int count = 0;
    portENTER_CRITICAL(&mux);
    if (connected) for (int i = 0; i < 2; i++) if (resolved[i]) {
        if (!count || endpoints[i].sin_addr.s_addr != out[0].sin_addr.s_addr || endpoints[i].sin_port != out[0].sin_port)
            out[count++] = endpoints[i];
    }
    portEXIT_CRITICAL(&mux);
    return count;
}

void destinations_status(cJSON *object)
{
    struct sockaddr_in saved[2];
    bool valid[2], online;
    portENTER_CRITICAL(&mux);
    memcpy(saved, endpoints, sizeof(saved));
    memcpy(valid, resolved, sizeof(valid));
    online = connected;
    portEXIT_CRITICAL(&mux);
    cJSON *array = cJSON_AddArrayToObject(object, "manual_destinations");
    if (!array) return;
    for (int i = 0; i < 2; i++) {
        const char *host = i ? bridge_settings.secondary_ip : bridge_settings.primary_ip;
        cJSON *row = cJSON_CreateObject();
        if (!row) return;
        cJSON_AddItemToArray(array, row);
        cJSON_AddStringToObject(row, "host", host);
        cJSON_AddNumberToObject(row, "port", i ? bridge_settings.secondary_port : bridge_settings.primary_port);
        cJSON_AddStringToObject(row, "state", !host[0] ? "disabled" : !online ? "disconnected" : valid[i] ? "resolved" : "unresolved");
        char address[16] = "";
        if (online && valid[i]) inet_ntop(AF_INET, &saved[i].sin_addr, address, sizeof(address));
        cJSON_AddStringToObject(row, "resolved_ip", address);
    }
}

static void resolve_task(void *arg)
{
    TickType_t due[2] = {0};
    unsigned last_epoch = 0;
    for (;;) {
        portENTER_CRITICAL(&mux);
        bool online = connected;
        unsigned generation = epoch;
        portEXIT_CRITICAL(&mux);
        if (generation != last_epoch) {
            memset(due, 0, sizeof(due));
            last_epoch = generation;
        }
        for (int i = 0; online && i < 2; i++) {
            const char *host = i ? bridge_settings.secondary_ip : bridge_settings.primary_ip;
            TickType_t now = xTaskGetTickCount();
            if (!host[0] || (due[i] && (int32_t)(now - due[i]) < 0)) continue;
            struct sockaddr_in address = {.sin_family = AF_INET,
                .sin_port = htons(i ? bridge_settings.secondary_port : bridge_settings.primary_port)};
            uint32_t numeric;
            bool literal = destination_ipv4(host, &numeric);
            bool ok = false;
            if (literal) {
                address.sin_addr.s_addr = htonl(numeric);
                ok = destination_unicast(numeric);
            } else {
                struct addrinfo hints = {.ai_family = AF_INET, .ai_socktype = SOCK_DGRAM};
                struct addrinfo *answer = NULL;
                if (getaddrinfo(host, NULL, &hints, &answer) == 0) {
                    for (struct addrinfo *item = answer; item; item = item->ai_next) {
                        if (item->ai_family != AF_INET || item->ai_addrlen < sizeof(struct sockaddr_in)) continue;
                        struct in_addr ip = ((struct sockaddr_in *)item->ai_addr)->sin_addr;
                        if (destination_unicast(ntohl(ip.s_addr))) {address.sin_addr = ip; ok = true; break;}
                    }
                }
                if (answer) freeaddrinfo(answer);
            }
            portENTER_CRITICAL(&mux);
            bool current = connected && epoch == generation;
            bool changed = resolved[i] != ok || (ok && endpoints[i].sin_addr.s_addr != address.sin_addr.s_addr);
            if (current) {resolved[i] = ok; endpoints[i] = address;}
            portEXIT_CRITICAL(&mux);
            if (current && changed) ESP_LOGI("destinations", "%s: %s", host, ok ? "resolved" : "unresolved; destination paused");
            // DNS cache TTLs are honored by lwIP. Retry failures sooner; jitter fleet lookups.
            due[i] = xTaskGetTickCount() + pdMS_TO_TICKS((ok ? 60000 : 10000) + esp_random() % 3000);
        }
        vTaskDelay(pdMS_TO_TICKS(250));
    }
}

void destinations_start(void)
{
    configASSERT(xTaskCreate(resolve_task, "destination_dns", 4096, NULL, 2, NULL) == pdPASS);
}
