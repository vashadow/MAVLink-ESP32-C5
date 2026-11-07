#include "management.h"
#include "settings.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

static esp_err_t reply(httpd_req_t *req, cJSON *j)
{
    char *text = j ? cJSON_PrintUnformatted(j) : NULL;
    cJSON_Delete(j);
    if (!text) return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "Out of memory");
    httpd_resp_set_type(req, "application/json");
    esp_err_t result = httpd_resp_sendstr(req, text); free(text); return result;
}

static bool unique_fields(const cJSON *j)
{
    for (const cJSON *a=j->child; a; a=a->next) {
        if (cJSON_IsArray(a)) return false;
        for (const cJSON *b=a->next; b; b=b->next) if (!strcmp(a->string,b->string)) return false;
        if (cJSON_IsObject(a) && !unique_fields(a)) return false;
    }
    return true;
}

static cJSON *read_json(httpd_req_t *req)
{
    char type[32];
    if (req->content_len<=0 || req->content_len>8192 ||
        httpd_req_get_hdr_value_str(req,"Content-Type",type,sizeof(type))!=ESP_OK || strcmp(type,"application/json")) return NULL;
    char *body=calloc(1,req->content_len+1);
    if (!body) return NULL;
    int offset=0;
    while (offset<req->content_len) {
        int got=httpd_req_recv(req,body+offset,req->content_len-offset);
        if (got<=0) { free(body); return NULL; }
        offset+=got;
    }
    // Bound parser stack before recursive JSON parsing; braces inside strings do not count.
    unsigned depth=0; bool quoted=false, escape=false, valid=true;
    for (int i=0;i<offset;i++) {
        char c=body[i];
        if (!c) { valid=false; break; }
        if (quoted) { if (escape) escape=false; else if (c=='\\') escape=true; else if (c=='"') quoted=false; }
        else if (c=='"') quoted=true;
        else if (c=='{' || c=='[') { if (++depth>6) { valid=false; break; } }
        else if (c=='}' || c==']') { if (!depth) { valid=false; break; } depth--; }
    }
    if (strstr(body,"\\u0000")) valid=false; // Decoded NUL would silently truncate configuration strings.
    cJSON *j=valid ? cJSON_ParseWithOpts(body,NULL,true) : NULL;
    free(body);
    if (!cJSON_IsObject(j) || !unique_fields(j)) { cJSON_Delete(j); return NULL; }
    return j;
}

static bool string(cJSON *j,const char *key,char *value,size_t size)
{
    cJSON *v=cJSON_GetObjectItemCaseSensitive(j,key);
    if (!cJSON_IsString(v) || strlen(v->valuestring)>=size) return false;
    strlcpy(value,v->valuestring,size); return true;
}
static bool integer(cJSON *j,const char *key,int *value)
{
    cJSON *v=cJSON_GetObjectItemCaseSensitive(j,key);
    if (!cJSON_IsNumber(v) || !isfinite(v->valuedouble) || v->valuedouble < -1000000 ||
        v->valuedouble > 1000000 || v->valuedouble!=v->valueint) return false;
    *value=v->valueint; return true;
}
static bool password(cJSON *j,const char *field,char *out,size_t size,const char *ssid,const char *old_ssid,const char *old)
{
    cJSON *v=cJSON_GetObjectItemCaseSensitive(j,field);
    if (v && !cJSON_IsString(v)) return false;
    if (v && v->valuestring[0]) return string(j,field,out,size);
    if (!ssid[0]) { out[0]=0; return true; }
    if (strcmp(ssid,old_ssid)) return false;
    strlcpy(out,old,size); return true;
}
static cJSON *network_json(bool secrets)
{
    cJSON *j=cJSON_CreateObject();
    if (!j) return NULL;
    cJSON_AddStringToObject(j,"backup_ssid",network_policy.backup_ssid);
    cJSON_AddNumberToObject(j,"backup_band",network_policy.backup_band);
    cJSON_AddBoolToObject(j,"backup_password_set",network_policy.backup_password[0]!=0);
    if (secrets) cJSON_AddStringToObject(j,"backup_password",network_policy.backup_password);
    cJSON_AddBoolToObject(j,"roaming",network_policy.roaming);
    cJSON_AddNumberToObject(j,"roam_threshold",network_policy.roam_threshold);
    cJSON_AddNumberToObject(j,"roam_gain",network_policy.roam_gain);
    return j;
}
static bool parse_network(cJSON *j,network_policy_t *p,const bridge_settings_t *s)
{
    cJSON *roam=cJSON_GetObjectItemCaseSensitive(j,"roaming");
    if (!cJSON_IsObject(j) || !cJSON_IsBool(roam) ||
        !string(j,"backup_ssid",p->backup_ssid,sizeof(p->backup_ssid)) ||
        !integer(j,"backup_band",&p->backup_band) || !integer(j,"roam_threshold",&p->roam_threshold) ||
        !integer(j,"roam_gain",&p->roam_gain) ||
        !password(j,"backup_password",p->backup_password,sizeof(p->backup_password),p->backup_ssid,network_policy.backup_ssid,network_policy.backup_password)) return false;
    p->version=1; p->roaming=cJSON_IsTrue(roam);
    return network_policy_validate(p,s)==NULL;
}

esp_err_t management_network_get(httpd_req_t *req) { return reply(req,network_json(false)); }

esp_err_t management_network_save(httpd_req_t *req,bool *restart)
{
    cJSON *j=read_json(req); network_policy_t next=network_policy;
    bool valid=parse_network(j,&next,&bridge_settings); cJSON_Delete(j);
    if (!valid) return httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"Invalid network policy; new backup SSIDs need a password. Threshold -90..-60 dBm, gain 8..25 dB.");
    if (settings_save_profile(&bridge_settings,settings_auto_recovery(),settings_device_name(),&next)!=ESP_OK)
        return httpd_resp_send_err(req,HTTPD_500_INTERNAL_SERVER_ERROR,"Could not save network policy");
    *restart=true;
    return httpd_resp_sendstr(req,"Network policy saved. Telemetry device restarting.");
}

esp_err_t management_backup(httpd_req_t *req)
{
    char query[24]={0};
    httpd_req_get_url_query_str(req,query,sizeof(query));
    bool secrets=!strcmp(query,"secrets=1");
    cJSON *root=cJSON_CreateObject(), *s=cJSON_CreateObject();
    if (!root || !s) { cJSON_Delete(root); cJSON_Delete(s); return reply(req,NULL); }
    cJSON_AddStringToObject(root,"format","MAVBridge-config"); cJSON_AddNumberToObject(root,"version",1);
    cJSON_AddStringToObject(root,"device_name",settings_device_name());
    cJSON_AddBoolToObject(root,"contains_wifi_passwords",secrets);
    cJSON_AddBoolToObject(root,"auto_recovery",settings_auto_recovery());
    cJSON_AddItemToObject(root,"settings",s);
    cJSON_AddStringToObject(s,"ssid",bridge_settings.ssid);
    cJSON_AddBoolToObject(s,"password_set",bridge_settings.password[0]!=0);
    if (secrets) cJSON_AddStringToObject(s,"password",bridge_settings.password);
    cJSON_AddStringToObject(s,"primary_ip",bridge_settings.primary_ip);
    cJSON_AddStringToObject(s,"secondary_ip",bridge_settings.secondary_ip);
    cJSON_AddNumberToObject(s,"band",bridge_settings.band); cJSON_AddNumberToObject(s,"baud",bridge_settings.baud);
    cJSON_AddNumberToObject(s,"local_port",bridge_settings.local_port);
    cJSON_AddNumberToObject(s,"primary_port",bridge_settings.primary_port);
    cJSON_AddNumberToObject(s,"secondary_port",bridge_settings.secondary_port);
    cJSON *network=network_json(secrets);
    if (!network) { cJSON_Delete(root); return reply(req,NULL); }
    cJSON_AddItemToObject(root,"network",network);
    // Login key, gateway pairing, notes and diagnostics are intentionally separate.
    httpd_resp_set_hdr(req,"Content-Disposition","attachment; filename=bridge-config.json");
    return reply(req,root);
}

esp_err_t management_restore(httpd_req_t *req,bool *restart)
{
    cJSON *body=read_json(req), *j=cJSON_GetObjectItemCaseSensitive(body,"backup");
    cJSON *apply=cJSON_GetObjectItemCaseSensitive(body,"apply"), *format=cJSON_GetObjectItemCaseSensitive(j,"format");
    cJSON *recovery=cJSON_GetObjectItemCaseSensitive(j,"auto_recovery"), *s=cJSON_GetObjectItemCaseSensitive(j,"settings");
    int version=0; char name[DEVICE_NAME_SIZE];
    bridge_settings_t next=bridge_settings; network_policy_t policy=network_policy;
    bool valid=cJSON_IsObject(j) && cJSON_IsBool(apply) && cJSON_IsString(format) &&
        !strcmp(format->valuestring,"MAVBridge-config") && integer(j,"version",&version) && version==1 &&
        string(j,"device_name",name,sizeof(name)) && device_name_valid(name) && cJSON_IsBool(recovery) &&
        cJSON_IsObject(s) && string(s,"ssid",next.ssid,sizeof(next.ssid)) &&
        password(s,"password",next.password,sizeof(next.password),next.ssid,bridge_settings.ssid,bridge_settings.password) &&
        string(s,"primary_ip",next.primary_ip,sizeof(next.primary_ip)) && string(s,"secondary_ip",next.secondary_ip,sizeof(next.secondary_ip)) &&
        integer(s,"band",&next.band) && integer(s,"baud",&next.baud) && integer(s,"local_port",&next.local_port) &&
        integer(s,"primary_port",&next.primary_port) && integer(s,"secondary_port",&next.secondary_port) &&
        !settings_validate(&next) && parse_network(cJSON_GetObjectItemCaseSensitive(j,"network"),&policy,&next);
    if (!valid) { cJSON_Delete(body); return httpd_resp_send_err(req,HTTPD_400_BAD_REQUEST,"Invalid/incompatible backup. Redacted passwords can only be retained for the same saved SSID."); }
    bool commit=cJSON_IsTrue(apply), auto_recovery=cJSON_IsTrue(recovery);
    cJSON_Delete(body);
    if (commit) {
        if (settings_save_profile(&next,auto_recovery,name,&policy)!=ESP_OK)
            return httpd_resp_send_err(req,HTTPD_500_INTERNAL_SERVER_ERROR,"Could not save configuration");
        *restart=true;
        return httpd_resp_sendstr(req,"Configuration restored. Telemetry device restarting; use its saved name or IP.");
    }
    cJSON *preview=cJSON_CreateObject();
    if (preview) {
        cJSON_AddBoolToObject(preview,"valid",true); cJSON_AddStringToObject(preview,"device_name",name);
        cJSON_AddStringToObject(preview,"ssid",next.ssid); cJSON_AddStringToObject(preview,"backup_ssid",policy.backup_ssid);
        cJSON_AddBoolToObject(preview,"roaming",policy.roaming); cJSON_AddBoolToObject(preview,"restart_required",true);
    }
    return reply(req,preview);
}
