#pragma once
#include <stdbool.h>

#define DEVICE_NAME_SIZE 33
// One DNS label; the original case is kept for display.
bool device_name_valid(const char *name);
void device_name_hostname(const char *name, char out[DEVICE_NAME_SIZE]);
