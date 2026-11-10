#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

esp_err_t telemetry_start(void);
// Copies a sample only. Statistics, serial commands and network run in a worker.
void telemetry_feed(const float acc_g[3], float pitch_deg, float roll_deg,
                    bool angle_valid, int64_t now_us);
