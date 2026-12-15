#include "test_check.h"
#include <math.h>
#include <stdio.h>
#include "posture.h"

static const float acc_flat[3] = {0, 0, 1};
static const float bias[3] = {0.15f, -2.25f, -0.85f};

static void calibrate(posture_t *s)
{
    posture_init(s);
    for (int i = 0; i <= 600; ++i)
        posture_update(s, acc_flat, bias, (int64_t)i * 50000);
    assert(s->calibrated && s->valid);
    assert(fabsf(s->gyro_dps[1]) < 0.0001f);
    assert(fabsf(s->pitch_rel_deg) < 0.001f);
}

static void synthetic_tests(void)
{
    posture_t s;
    calibrate(&s);
    // A 30-degree body rotation around X should give positive roll.
    for (int i = 1; i <= 20; ++i) {
        float r = i * 1.5f * 0.01745329252f;
        float a[3] = {0, sinf(r), cosf(r)};
        float g[3] = {bias[0] + 30, bias[1], bias[2]};
        assert(posture_update(&s, a, g, 30000000 + i * INT64_C(50000)));
    }
    assert(fabsf(s.roll_rel_deg - 30) < 0.2f);
    assert(fabsf(s.pitch_rel_deg) < 0.1f);
    calibrate(&s);
    for (int i = 1; i <= 20; ++i) {
        float r = i * 1.5f * 0.01745329252f;
        float a[3] = {-sinf(r), 0, cosf(r)};
        float g[3] = {bias[0], bias[1] + 30, bias[2]};
        posture_update(&s, a, g, 30000000 + i * INT64_C(50000));
    }
    assert(fabsf(s.pitch_rel_deg - 30) < 0.2f);
    assert(fabsf(s.roll_rel_deg) < 0.1f);
    // High linear acceleration is not used to correct the gravity estimate.
    const float high_acc[3] = {0, 0, 2};
    assert(posture_update(&s, high_acc, bias, 31050000));
    assert(!s.acc_usable && isfinite(s.pitch_deg));
    // A long data gap with unusable gravity invalidates output until reacquired.
    assert(!posture_update(&s, high_acc, bias, 32000000));
    assert(!s.valid);
    assert(posture_update(&s, acc_flat, bias, 32050000));
    assert(fabsf(s.pitch_deg) < 0.01f);
    assert(!posture_update(&s, acc_flat, bias, 32050000)); // repeated timestamp
    const float nan_acc[3] = {NAN, 0, 1};
    assert(!posture_update(&s, nan_acc, bias, 32100000));

    posture_init(&s);
    for (int i = 0; i < 400; ++i) posture_update(&s, acc_flat, bias, i * INT64_C(50000));
    float moving[3] = {20, 0, 0};
    posture_update(&s, acc_flat, moving, 20000000);
    assert(!s.calibrated && s.samples == 0);
    for (int i = 401; i <= 800; ++i) posture_update(&s, acc_flat, bias, i * INT64_C(50000));
    assert(!s.calibrated);
    // Even gentle sustained tilt must not be accepted as stationary calibration.
    posture_init(&s);
    for (int i = 0; i <= 650; ++i) {
        float r = i * 0.05f * 0.01745329252f;
        float a[3] = {0, sinf(r), cosf(r)};
        float g[3] = {bias[0] + 1, bias[1], bias[2]};
        posture_update(&s, a, g, i * INT64_C(50000));
    }
    assert(!s.calibrated);
    puts("PASS: stationary bias, axis signs, acceleration rejection, missing data, motion restart");
}

static void desk_vibration(void)
{
    posture_t s;
    posture_init(&s);
    for (int i = 0; i <= 600; ++i) {
        // A brief, symmetric mechanical disturbance every second. The
        // board's average orientation and gyro bias do not actually change.
        float impulse = i % 20 == 6 ? 1 : i % 20 == 7 ? -1 : 0;
        const float g[] = {bias[0] + 1.5f*impulse, bias[1], bias[2]};
        const float a[] = {0, 0.02f*impulse, 1};
        posture_update(&s, a, g, i * INT64_C(50000));
        if (i < 600) assert(!s.calibrated);
    }
    assert(s.calibrated && fabsf(s.gyro_bias[0] - bias[0]) < 0.001f);
    assert(fabsf(s.zero_roll_deg) < 0.001f);

    // Neither sustained oscillation nor a shift of the gravity vector is
    // stationary, even if the gyro average stays at its original bias.
    for (int test = 0; test < 2; ++test) {
        posture_init(&s);
        for (int i = 0; i <= 650; ++i) {
            float impulse = (i % 2) ? 1 : -1;
            const float g[] = {bias[0] + (test ? 0 : impulse), bias[1], bias[2]};
            const float a[] = {0, test && i > 480 ? 0.024f : 0, 1};
            posture_update(&s, a, g, i * INT64_C(50000));
        }
        assert(!s.calibrated);
    }
    puts("PASS: intermittent desk noise tolerated, persistent motion and slow drift rejected");
}

static void replay(const char *path, bool prewarm)
{
    FILE *f = fopen(path, "r");
    assert(f);
    posture_t s;
    posture_init(&s);
    char line[1024];
    int64_t base_us = 0;
    if (prewarm) {
        // Let the detector find a stationary interval, then replay all motions.
        while (fgets(line, sizeof(line), f)) {
            double timestamp;
            int raw[6];
            if (sscanf(line, "%lf,%d,%d,%d,%d,%d,%d", &timestamp,
                       &raw[0], &raw[1], &raw[2], &raw[3], &raw[4], &raw[5]) != 7) continue;
            float a[3], g[3];
            for (int i = 0; i < 3; ++i) { a[i] = raw[i] * .000061f; g[i] = raw[i+3] * .00875f; }
            posture_update(&s, a, g, (int64_t)timestamp);
            if (s.calibrated) break;
        }
        assert(s.calibrated);
        base_us = s.last_us + 50000;
        rewind(f);
    }
    int count = 0, valid_count = 0;
    double first = -1, calibrated_at = -1;
    float min_pitch = 180, max_pitch = -180, min_roll = 180, max_roll = -180;
    while (fgets(line, sizeof(line), f)) {
        double timestamp;
        int raw[6];
        if (sscanf(line, "%lf,%d,%d,%d,%d,%d,%d", &timestamp,
                   &raw[0], &raw[1], &raw[2], &raw[3], &raw[4], &raw[5]) != 7) continue;
        if (first < 0) first = timestamp;
        ++count;
        float a[3], g[3];
        for (int i = 0; i < 3; ++i) { a[i] = raw[i] * .000061f; g[i] = raw[i+3] * .00875f; }
        int64_t clock_us = prewarm ? base_us + (int64_t)(timestamp - first) : (int64_t)timestamp;
        if (!posture_update(&s, a, g, clock_us)) continue;
        if (calibrated_at < 0) calibrated_at = (timestamp - first) / 1e6;
        ++valid_count;
        assert(isfinite(s.pitch_deg) && isfinite(s.roll_deg));
        min_pitch = fminf(min_pitch, s.pitch_rel_deg); max_pitch = fmaxf(max_pitch, s.pitch_rel_deg);
        min_roll = fminf(min_roll, s.roll_rel_deg); max_roll = fmaxf(max_roll, s.roll_rel_deg);
    }
    fclose(f);
    assert(count == 5733 && valid_count > 1000);
    // First stable interval in the 5733-row bench log is about 60..99 s.
    // A previous detector discarded those samples due to isolated spikes.
    if (!prewarm) assert(calibrated_at > 89 && calibrated_at < 94);
    if (prewarm) assert(min_pitch < -20 && max_pitch > 20 && min_roll < -30 && max_roll > 30);
    assert(fabsf(s.pitch_rel_deg) < 1 && fabsf(s.roll_rel_deg) < 1);
    printf("PASS: replay (precalibrated=%d) %d rows, calibrated at %.2fs, valid=%d, pitch=[%.2f,%.2f], roll=[%.2f,%.2f], final=[%.3f,%.3f]\n",
           prewarm, count, calibrated_at, valid_count, min_pitch, max_pitch, min_roll, max_roll,
           s.pitch_rel_deg, s.roll_rel_deg);
}

int main(int argc, char **argv)
{
    synthetic_tests();
    desk_vibration();
    if (argc == 2) { replay(argv[1], false); replay(argv[1], true); }
    return 0;
}
