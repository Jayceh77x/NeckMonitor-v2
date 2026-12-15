#include "posture.h"

#include <math.h>

#include <string.h>

#define RAD_TO_DEG 57.29577951308232f
#define DEG_TO_RAD 0.017453292519943295f
#define MAX_GAP_US 150000
#define CAL_BLOCK 20u  // One second at the nominal sample rate.

static float norm(const float v[3])
{
    return sqrtf(v[0]*v[0] + v[1]*v[1] + v[2]*v[2]);
}

static void angles(posture_t *s)
{
    s->pitch_deg = atan2f(-s->gravity[0], hypotf(s->gravity[1], s->gravity[2])) * RAD_TO_DEG;
    s->roll_deg = atan2f(s->gravity[1], s->gravity[2]) * RAD_TO_DEG;
    s->pitch_rel_deg = remainderf(s->pitch_deg - s->zero_pitch_deg, 360.0f);
    s->roll_rel_deg = remainderf(s->roll_deg - s->zero_roll_deg, 360.0f);
}

static void clear_window(posture_t *s)
{
    s->samples = 0;
    s->window_start_us = 0;
    memset(s->acc_mean, 0, sizeof(s->acc_mean));
    memset(s->gyro_mean, 0, sizeof(s->gyro_mean));
    memset(s->acc_m2, 0, sizeof(s->acc_m2));
    memset(s->gyro_m2, 0, sizeof(s->gyro_m2));
    memset(s->block_acc, 0, sizeof(s->block_acc));
    memset(s->block_gyro, 0, sizeof(s->block_gyro));
}

void posture_init(posture_t *s)
{

    memset(s, 0, sizeof(*s));
    s->last_us = -1;
    s->pitch_deg = s->roll_deg = NAN;
    s->pitch_rel_deg = s->roll_rel_deg = NAN;
    for (int i = 0; i < 3; ++i) s->gyro_dps[i] = NAN;
}

bool posture_update(posture_t *s, const float acc[3], const float gyro[3], int64_t now_us)
{
    bool finite = now_us >= 0;
    for (int i = 0; i < 3; ++i) finite = finite && isfinite(acc[i]) && isfinite(gyro[i]);
    const int64_t gap = s->last_us < 0 ? 0 : now_us - s->last_us;
    if (!finite || (s->last_us >= 0 && gap <= 0)) {
        if (!s->calibrated) clear_window(s);
        s->valid = false;
        return false;
    }
    s->last_us = now_us;
    s->acc_norm_g = norm(acc);
    s->acc_usable = s->acc_norm_g >= 0.85f && s->acc_norm_g <= 1.15f;

    if (!s->calibrated) {
        bool stationary = s->acc_usable;
        for (int i = 0; i < 3; ++i) stationary = stationary && fabsf(gyro[i]) < 10.0f;
        if (!stationary || gap > MAX_GAP_US) {
            clear_window(s);
            return false;
        }
        if (s->samples == 0) s->window_start_us = now_us;
        ++s->samples;
        for (int i = 0; i < 3; ++i) {
            double da = acc[i] - s->acc_mean[i];
            double dg = gyro[i] - s->gyro_mean[i];
            s->acc_mean[i] += da / s->samples;
            s->gyro_mean[i] += dg / s->samples;
            s->acc_m2[i] += da * (acc[i] - s->acc_mean[i]);
            s->gyro_m2[i] += dg * (gyro[i] - s->gyro_mean[i]);
            // Desk vibration can produce isolated gyro spikes in an otherwise
            // fixed board. Reject handling immediately, then bound both noise
            // and drift of the one-second means over the full 30 s reference.
            stationary = stationary && fabs(acc[i] - s->acc_mean[i]) < 0.06
                         && fabs(gyro[i] - s->gyro_mean[i]) < 5.0;
            s->block_acc[i] += acc[i];
            s->block_gyro[i] += gyro[i];
            if (s->samples % CAL_BLOCK == 0) {
                stationary = stationary && fabs(s->block_acc[i]/CAL_BLOCK - s->acc_mean[i]) < 0.014
                             && fabs(s->block_gyro[i]/CAL_BLOCK - s->gyro_mean[i]) < 0.8
                             && s->acc_m2[i] / s->samples < 0.0001
                             && s->gyro_m2[i] / s->samples < 0.36;
                s->block_acc[i] = s->block_gyro[i] = 0;
            }
        }
        if (!stationary) {
            clear_window(s);
            return false;
        }
        if (now_us - s->window_start_us < POSTURE_CAL_SECONDS * INT64_C(1000000)
            || s->samples < POSTURE_CAL_SECONDS * 20) return false;
        for (int i = 0; i < 3; ++i) {
            s->gyro_bias[i] = (float)s->gyro_mean[i];
            s->gravity[i] = (float)s->acc_mean[i];
        }
        float length = norm(s->gravity);
        for (int i = 0; i < 3; ++i) s->gravity[i] /= length;
        angles(s);
        s->zero_pitch_deg = s->pitch_deg;
        s->zero_roll_deg = s->roll_deg;
        s->calibrated = true;
    } else {
        if (!s->valid || gap > MAX_GAP_US) {
            // Never integrate across missing time. Reacquire gravity if trustworthy.
            if (!s->acc_usable) {
                s->valid = false;
                return false;
            }
            for (int i = 0; i < 3; ++i) s->gravity[i] = acc[i] / s->acc_norm_g;
        } else {
            float dt = (float)gap * 1e-6f;
            float omega[3];
            for (int i = 0; i < 3; ++i) omega[i] = (gyro[i] - s->gyro_bias[i]) * DEG_TO_RAD;
            int steps = (int)ceilf(dt / 0.01f);
            float h = dt / steps;
            for (int step = 0; step < steps; ++step) {
                float x = s->gravity[0], y = s->gravity[1], z = s->gravity[2];
                // Gravity in body coordinates: dg/dt = g cross omega.
                s->gravity[0] += h * (y*omega[2] - z*omega[1]);
                s->gravity[1] += h * (z*omega[0] - x*omega[2]);
                s->gravity[2] += h * (x*omega[1] - y*omega[0]);
                float length = norm(s->gravity);
                for (int i = 0; i < 3; ++i) s->gravity[i] /= length;
            }
            if (s->acc_usable) {
                float weight = dt / (0.5f + dt);
                for (int i = 0; i < 3; ++i)
                    s->gravity[i] += weight * (acc[i] / s->acc_norm_g - s->gravity[i]);
                float length = norm(s->gravity);
                for (int i = 0; i < 3; ++i) s->gravity[i] /= length;
            }
        }
    }
    for (int i = 0; i < 3; ++i) s->gyro_dps[i] = gyro[i] - s->gyro_bias[i];
    angles(s);
    s->valid = true;
    return true;
}
