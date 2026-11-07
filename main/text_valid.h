#pragma once
#include <stdbool.h>
#include <stddef.h>

// Strict UTF-8; reject embedded NUL, overlong encodings, surrogates and controls
// other than tab/newline/CR. Storage, API and browser all count UTF-8 bytes.
static inline bool notes_text_valid(const unsigned char *s, size_t length)
{
    for (size_t i = 0; i < length;) {
        unsigned c = s[i++], value, count, minimum;
        if (c < 128) { if ((c < 32 && c != 9 && c != 10 && c != 13) || c == 127) return false; continue; }
        if (c >= 0xc2 && c <= 0xdf) { value = c & 31; count = 1; minimum = 0x80; }
        else if (c >= 0xe0 && c <= 0xef) { value = c & 15; count = 2; minimum = 0x800; }
        else if (c >= 0xf0 && c <= 0xf4) { value = c & 7; count = 3; minimum = 0x10000; }
        else return false;
        if (count > length-i) return false;
        while (count--) { c = s[i++]; if ((c & 0xc0) != 0x80) return false; value = (value << 6) | (c & 63); }
        if (value < minimum || value > 0x10ffff || (value >= 0xd800 && value <= 0xdfff)) return false;
    }
    return true;
}
