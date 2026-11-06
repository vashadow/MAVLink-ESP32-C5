#include "device_name.h"
#include <stddef.h>
#include <string.h>

static bool letter(unsigned char c)
{
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
}

bool device_name_valid(const char *name)
{
    if (!name) return false;
    size_t length = strlen(name);
    if (!length || length >= DEVICE_NAME_SIZE || !letter(name[0]) || name[length-1] == '-') return false;
    for (size_t i = 0; i < length; i++) {
        unsigned char c = name[i];
        if (!letter(c) && !(c >= '0' && c <= '9') && c != '-') return false;
    }
    return true;
}

void device_name_hostname(const char *name, char out[DEVICE_NAME_SIZE])
{
    size_t i = 0;
    for (; name[i] && i < DEVICE_NAME_SIZE-1; i++) {
        unsigned char c = name[i];
        out[i] = c >= 'A' && c <= 'Z' ? c + ('a'-'A') : c;
    }
    out[i] = 0;
}
