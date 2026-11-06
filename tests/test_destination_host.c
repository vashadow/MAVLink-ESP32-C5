#include "destination_host.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

int main(void)
{
    const char *valid[] = {"dragon.dm", "DRAGON.dm", "ground-station", "gcs2.lan", "192.168.2.187", "10.1.2.3", "169.254.2.3"};
    const char *invalid[] = {"", "0.0.0.0", "127.0.0.1", "224.0.0.1", "255.255.255.255", "0.1.2.3",
        "192.168.1.999", "192.168.001.1", "1234", "1.2.3", "1.2.3.4.5", "http://dragon.dm", "dragon.dm:14550",
        "dragon.dm/path", " dragon.dm", "dragon.dm ", "-dragon.dm", "dragon-.dm", "dragon..dm", "dragon.dm.", "_gcs.dm", "::1"};
    for (unsigned i = 0; i < sizeof(valid)/sizeof(valid[0]); i++) assert(destination_host_valid(valid[i], false));
    for (unsigned i = 0; i < sizeof(invalid)/sizeof(invalid[0]); i++) assert(!destination_host_valid(invalid[i], false));
    assert(destination_host_valid("", true));
    assert(!destination_host_valid(NULL, true));
    uint32_t ip;
    assert(destination_ipv4("192.168.2.187", &ip) && ip == 0xc0a802bb);
    assert(!destination_ipv4("dragon.dm", &ip));
    char host[256];
    memset(host, 'a', 63); host[63] = 0; assert(destination_host_valid(host, false));
    host[63] = 'a'; host[64] = 0; assert(!destination_host_valid(host, false));
    memset(host, 'a', 253); host[63] = host[127] = host[191] = '.'; host[253] = 0;
    assert(destination_host_valid(host, false));
    host[253] = 'a'; host[254] = 0; assert(!destination_host_valid(host, false));
    puts("Destination IPv4/hostname validation: PASS");
    return 0;
}
