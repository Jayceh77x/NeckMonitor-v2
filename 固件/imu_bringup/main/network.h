#pragma once

#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

// Starts a background Wi-Fi/SNTP task; no blocking waits in the IMU loop.
esp_err_t network_start(void);
bool network_is_connected(void);
// True only after a successful SNTP notification and a representable Unix time.
bool network_get_unix_time(int64_t *seconds);
