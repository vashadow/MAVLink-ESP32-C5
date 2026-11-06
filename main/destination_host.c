#include "destination_host.h"
#include <stddef.h>
#include <string.h>

bool destination_unicast(uint32_t value)
{
    unsigned first = value >> 24;
    return first != 0 && first != 127 && first < 224;
}

bool destination_ipv4(const char *text, uint32_t *value)
{
    uint32_t result = 0;
    for (int part = 0; part < 4; part++) {
        unsigned number = 0, digits = 0;
        const char *start = text;
        while (*text >= '0' && *text <= '9') {
            if (++digits > 3) return false;
            number = number * 10 + (*text++ - '0');
        }
        if (!digits || number > 255 || (digits > 1 && *start == '0')) return false;
        result = (result << 8) | number;
        if (part < 3) { if (*text++ != '.') return false; }
        else if (*text) return false;
    }
    if (value) *value = result;
    return true;
}

bool destination_host_valid(const char *text, bool optional)
{
    if (!text) return false;
    size_t length = strlen(text);
    if (!length) return optional;
    if (length >= DESTINATION_HOST_SIZE) return false;
    uint32_t address;
    if (destination_ipv4(text, &address)) return destination_unicast(address);
    bool numeric = true;
    size_t label = 0;
    for (size_t i = 0; i < length; i++) {
        char c = text[i];
        if (c == '.') {
            if (!label || text[i-1] == '-') return false;
            label = 0;
        } else {
            bool alnum = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9');
            if ((!alnum && c != '-') || (!label && c == '-') || ++label > 63) return false;
            if (c < '0' || c > '9') numeric = false;
        }
    }
    // Numeric/dotted malformed IPv4 must not become a DNS or legacy numeric lookup.
    return !numeric && label && text[length-1] != '-';
}
