#pragma once

#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#ifdef ESP_PLATFORM
#include "esp_err.h"
#else
typedef int esp_err_t;
#endif

// Little-endian binary representation of one firmware CSV sample.
typedef struct {
    int64_t us;
    int16_t raw[6];
    uint8_t calibrated, valid, usable, reserved;
    float angles[4], gyro[3], norm;
} capture_sample_t;
_Static_assert(sizeof(capture_sample_t) == 56, "Unexpected sample ABI");

esp_err_t capture_init(const char *pop, const char *suffix);
void capture_set_link_status(const char *status, size_t length);
void capture_feed(const capture_sample_t *sample);
bool capture_recording(void);
void capture_poll(bool wake, bool record);
bool capture_allow_provision(void);
