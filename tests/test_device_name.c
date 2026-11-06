#include "device_name.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

int main(void)
{
    const char *valid[] = {"ShowDrone1", "a", "A-1", "MAVBridge-001122aabbcc", "abcdefghijklmnopqrstuvwxyz123456"};
    const char *invalid[] = {"", "1Drone", "-drone", "drone-", "Show Drone", "drone.local", "drone.dm",
        "http://drone", "drone:80", "drone_name", "<script>", "drone\n", "dr\xc3\xb6ne", "abcdefghijklmnopqrstuvwxyz1234567"};
    assert(!device_name_valid(NULL));
    for (size_t i = 0; i < sizeof(valid)/sizeof(valid[0]); i++) assert(device_name_valid(valid[i]));
    for (size_t i = 0; i < sizeof(invalid)/sizeof(invalid[0]); i++) assert(!device_name_valid(invalid[i]));
    char host[DEVICE_NAME_SIZE];
    device_name_hostname("ShowDrone1", host); assert(!strcmp(host, "showdrone1"));
    device_name_hostname(valid[4], host); assert(strlen(host) == 32);
    puts("Device-name validation passed");
    return 0;
}
