#include "discovery.h"
#include "settings.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "esp_mac.h"
#include "esp_random.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/inet.h"
#include "psa/crypto.h"
#include "nvs.h"

#define DISCOVERY_PORT 14620
static bool enabled = true;
static char gateway_id[33], module_mac[13];
static bool selected;
static uint32_t connection_epoch;
static struct sockaddr_in endpoint;
static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;

static bool hex_string(const char *s, size_t length)
{
    if (!s || strlen(s) != length) return false;
    for (size_t i=0; i<length; i++) if (!((s[i]>='0' && s[i]<='9') || (s[i]>='a' && s[i]<='f'))) return false;
    return true;
}

esp_err_t discovery_save(bool value, const char *id)
{
    if (!id || (id[0] && !hex_string(id,32))) return ESP_ERR_INVALID_ARG;
    nvs_handle_t h;
    esp_err_t result=nvs_open("gateway",NVS_READWRITE,&h);
    if (result != ESP_OK) return result;
    result=nvs_set_str(h,"id",id);
    if (result==ESP_OK) result=nvs_set_u8(h,"enabled",value);
    if (result==ESP_OK) result=nvs_commit(h);
    nvs_close(h);
    return result;
}

void discovery_init(void)
{
    uint8_t mac[6];ESP_ERROR_CHECK(esp_read_mac(mac,ESP_MAC_WIFI_STA));
    for (int i=0;i<6;i++) snprintf(module_mac+2*i,3,"%02x",mac[i]);
    nvs_handle_t h;
    if (nvs_open("gateway",NVS_READONLY,&h)==ESP_OK) {
        uint8_t flag=1;size_t size=sizeof(gateway_id);
        if (nvs_get_u8(h,"enabled",&flag)==ESP_OK) enabled=flag==1;
        if (nvs_get_str(h,"id",gateway_id,&size)!=ESP_OK || !hex_string(gateway_id,32)) gateway_id[0]=0;
        nvs_close(h);
    }
}

void discovery_reset(void)
{
    portENTER_CRITICAL(&mux);selected=false;connection_epoch++;portEXIT_CRITICAL(&mux);
}

bool discovery_destination(struct sockaddr_in *out)
{
    portENTER_CRITICAL(&mux);bool active=selected;if(active) *out=endpoint;portEXIT_CRITICAL(&mux);
    return active;
}

void discovery_status(cJSON *j)
{
    cJSON_AddStringToObject(j,"module_mac",module_mac);
    cJSON_AddBoolToObject(j,"discovery_enabled",enabled);
    cJSON_AddStringToObject(j,"paired_gateway",gateway_id);
    struct sockaddr_in target;bool active=discovery_destination(&target);
    cJSON_AddStringToObject(j,"destination_source",active?"paired_gateway":"manual_fallback");
    char address[16]="";
    if(active) inet_ntop(AF_INET,&target.sin_addr,address,sizeof(address));
    cJSON_AddStringToObject(j,"discovered_gateway_ip",address);
    cJSON_AddNumberToObject(j,"discovered_gateway_port",active?ntohs(target.sin_port):0);
}

static bool signed_proof(const char *text, uint8_t digest[32])
{
    if(psa_crypto_init()!=PSA_SUCCESS) return false;
    psa_key_attributes_t attributes=PSA_KEY_ATTRIBUTES_INIT;
    psa_set_key_type(&attributes,PSA_KEY_TYPE_HMAC);
    psa_set_key_algorithm(&attributes,PSA_ALG_HMAC(PSA_ALG_SHA_256));
    psa_set_key_usage_flags(&attributes,PSA_KEY_USAGE_SIGN_MESSAGE);
    const char *key=settings_access_key();mbedtls_svc_key_id_t handle=0;
    psa_status_t result=psa_import_key(&attributes,(const uint8_t*)key,strlen(key),&handle);
    psa_reset_key_attributes(&attributes);
    if(result!=PSA_SUCCESS) return false;
    size_t length=0;
    result=psa_mac_compute(handle,PSA_ALG_HMAC(PSA_ALG_SHA_256),(const uint8_t*)text,strlen(text),digest,32,&length);
    psa_destroy_key(handle);
    return result==PSA_SUCCESS && length==32;
}

static void discovery_task(void *arg)
{
    int sock=socket(AF_INET,SOCK_DGRAM,IPPROTO_UDP);
    if(sock<0) {vTaskDelete(NULL);return;}
    int yes=1;setsockopt(sock,SOL_SOCKET,SO_BROADCAST,&yes,sizeof(yes));
    struct timeval timeout={.tv_sec=1};setsockopt(sock,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof(timeout));
    struct sockaddr_in broadcast={.sin_family=AF_INET,.sin_port=htons(DISCOVERY_PORT),.sin_addr.s_addr=INADDR_BROADCAST};
    for(;;) {
        wifi_ap_record_t ap;
        if(bridge_in_recovery() || esp_wifi_sta_get_ap_info(&ap)!=ESP_OK) {
            portENTER_CRITICAL(&mux);selected=false;portEXIT_CRITICAL(&mux);
            vTaskDelay(pdMS_TO_TICKS(1000));continue;
        }
        struct sockaddr_in existing;
        bool active=discovery_destination(&existing);
        portENTER_CRITICAL(&mux);uint32_t query_epoch=connection_epoch;portEXIT_CRITICAL(&mux);
        uint8_t random[16];char nonce[33];esp_fill_random(random,sizeof(random));
        for(int i=0;i<16;i++) snprintf(nonce+2*i,3,"%02x",random[i]);
        char request[384];int size=snprintf(request,sizeof(request),"{\"magic\":\"MAVGW1\",\"nonce\":\"%s\",\"mac\":\"%s\",\"gateway\":\"%s\",\"local_port\":%d,\"device_name\":\"%s\",\"hostname\":\"%s\"}",nonce,module_mac,enabled&&!active?gateway_id:"",bridge_settings.local_port,settings_device_name(),settings_hostname());
        sendto(sock,request,size,0,(struct sockaddr*)&broadcast,sizeof(broadcast));
        if (active || !enabled) { vTaskDelay(pdMS_TO_TICKS(15000+(esp_random()%2000))); continue; }
        for(int attempt=0;attempt<2;attempt++) {
            char buffer[512];struct sockaddr_in source;socklen_t source_size=sizeof(source);
            int got=recvfrom(sock,buffer,sizeof(buffer)-1,0,(struct sockaddr*)&source,&source_size);
            if(got<=0) continue;
            buffer[got]=0;
            // Replies have a flat schema. Reject nesting before recursive JSON parsing
            // so unauthenticated LAN traffic cannot exhaust this task's stack.
            int opens=0,closes=0;bool flat=true;
            for(int i=0;i<got;i++) {if(buffer[i]=='{')opens++;if(buffer[i]=='}')closes++;if(buffer[i]=='[' || buffer[i]==']')flat=false;}
            if(!flat || opens!=1 || closes!=1) continue;
            cJSON *j=cJSON_Parse(buffer);
            cJSON *magic=cJSON_GetObjectItemCaseSensitive(j,"magic"),*n=cJSON_GetObjectItemCaseSensitive(j,"nonce"),*id=cJSON_GetObjectItemCaseSensitive(j,"gateway"),*ip=cJSON_GetObjectItemCaseSensitive(j,"ip"),*p=cJSON_GetObjectItemCaseSensitive(j,"port"),*sig=cJSON_GetObjectItemCaseSensitive(j,"hmac");
            bool valid=gateway_id[0] && cJSON_IsString(magic) && !strcmp(magic->valuestring,"MAVGW1") && cJSON_IsString(n) && !strcmp(n->valuestring,nonce) && cJSON_IsString(id) && !strcmp(id->valuestring,gateway_id) && cJSON_IsString(ip) && cJSON_IsNumber(p) && p->valuedouble==p->valueint && p->valueint>=1024 && p->valueint<=65535 && cJSON_IsString(sig) && hex_string(sig->valuestring,64) && ntohs(source.sin_port)==DISCOVERY_PORT;
            struct in_addr address;
            valid=valid && inet_pton(AF_INET,ip->valuestring,&address)==1 && address.s_addr==source.sin_addr.s_addr;
            if(valid) {
                char text[192],expected[65];uint8_t digest[32];
                snprintf(text,sizeof(text),"MAVGW1|%s|%s|%s|%s|%d|%d",nonce,module_mac,gateway_id,ip->valuestring,p->valueint,bridge_settings.local_port);
                valid=signed_proof(text,digest);
                if(valid) {
                    for(int i=0;i<32;i++) snprintf(expected+2*i,3,"%02x",digest[i]);
                    unsigned diff=0;for(int i=0;i<64;i++)diff|=expected[i]^sig->valuestring[i];valid=diff==0;
                }
                if(valid) {
                    source.sin_port=htons(p->valueint);
                    portENTER_CRITICAL(&mux);
                    // A reply queued before a disconnect cannot select an old endpoint
                    // after the Wi-Fi event handler has invalidated this connection.
                    valid=connection_epoch==query_epoch;
                    if(valid) {endpoint=source;selected=true;}
                    portEXIT_CRITICAL(&mux);
                }
            }
            cJSON_Delete(j);
            if(valid) break;
        }
        vTaskDelay(pdMS_TO_TICKS(3000+(esp_random()%2000)));
    }
}

void discovery_start(void)
{
    configASSERT(xTaskCreate(discovery_task,"gateway_discovery",6144,NULL,2,NULL)==pdPASS);
}
