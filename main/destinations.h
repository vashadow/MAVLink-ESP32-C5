#pragma once
#include <stdbool.h>
#include "lwip/sockets.h"
#include "cJSON.h"

void destinations_start(void);
void destinations_connection(bool connected);
int destinations_snapshot(struct sockaddr_in out[2]);
void destinations_status(cJSON *object);
