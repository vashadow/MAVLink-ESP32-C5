#pragma once
#include <stdbool.h>
#include <stdint.h>

#define DESTINATION_HOST_SIZE 254
bool destination_ipv4(const char *text, uint32_t *value);
bool destination_unicast(uint32_t value);
bool destination_host_valid(const char *text, bool optional);
