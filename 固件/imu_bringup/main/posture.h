#pragma once

#include <stdbool.h>
#include <stdint.h>

// Bench-test settings, not neck posture thresholds or a frozen cloud contract.
#define POSTURE_CAL_SECONDS 30

typedef struct {
    bool calibrated;
    bool valid;
    bool acc_usable;
    unsigned samples;
    int64_t window_start_us;
    int64_t last_us;
    double acc_mean[3], gyro_mean[3];
    double acc_m2[3], gyro_m2[3];
    double block_acc[3], block_gyro[3];
    float gyro_bias[3];
    float gravity[3];
    float pitch_deg, roll_deg;
    float zero_pitch_deg, zero_roll_deg;
    float pitch_rel_deg, roll_rel_deg;
    float gyro_dps[3];
    float acc_norm_g;
} posture_t;

void posture_init(posture_t *state);
// Input: g, degrees/second, monotonic device microseconds. No heap or ESP-IDF API.
// false means waiting for calibration or an invalid sample; angles are not ready.
bool posture_update(posture_t *state, const float acc[3], const float gyro[3], int64_t now_us);
