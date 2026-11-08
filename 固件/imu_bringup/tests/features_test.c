#include <assert.h>
#include <limits.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "features.h"

static const float FLAT[3] = {0, 0, 1};

static feature_snapshot_t flat_window(feature_window_t *window, int64_t step)
{
    feature_snapshot_t snapshot;
    features_reset(window);
    for (int i = 0; i < FEATURE_SAMPLES; ++i)
        features_add(window, FLAT, 12.25f, -3.5f, (int64_t)i * step);
    assert(features_snapshot(window, &snapshot));
    return snapshot;
}

static void stationary_and_sliding(void)
{
    feature_window_t window;
    feature_snapshot_t snapshot;
    features_reset(&window);
    assert(!features_snapshot(&window, &snapshot));
    for (int i = 0; i < FEATURE_SAMPLES - 1; ++i)
        assert(!features_add(&window, FLAT, 12.25f, -3.5f, (int64_t)i * 50000));
    assert(!features_snapshot(&window, &snapshot));
    assert(features_add(&window, FLAT, 12.25f, -3.5f, 5000000));
    assert(features_snapshot(&window, &snapshot));
    assert(snapshot.samples == 101 && snapshot.first_us == 0 && snapshot.last_us == 5000000);
    assert(snapshot.pitch == 1225 && snapshot.roll == -350 && snapshot.motion_var == 0);
    assert(fabs(snapshot.variance_g2) < 1e-15);

    assert(features_add(&window, FLAT, 12.25f, -3.5f, 5050000));
    assert(features_snapshot(&window, &snapshot));
    assert(snapshot.samples == 101 && snapshot.first_us == 50000 && snapshot.last_us == 5050000);
    puts("PASS: 101-point stationary statistics and sliding window");
}

static void known_variance_and_clamping(void)
{
    feature_window_t window;
    feature_snapshot_t snapshot;
    features_reset(&window);
    for (int i = 0; i < FEATURE_SAMPLES; ++i) {
        float a[3] = {(float)(i % 2), (float)(2 * (i % 2)), 1};
        features_add(&window, a, -360, 360, (int64_t)i * 50000);
    }
    assert(features_snapshot(&window, &snapshot));
    double proportion = 50.0 / 101.0;
    double expected = 5.0 * proportion * (1.0 - proportion);
    assert(fabs(snapshot.variance_g2 - expected) < 1e-12);
    assert(snapshot.motion_var == (int)lround(expected * 10000));
    assert(snapshot.pitch == -18000 && snapshot.roll == 0);

    features_reset(&window);
    for (int i = 0; i < FEATURE_SAMPLES; ++i) {
        float a[3] = {(float)(10 * (i % 2)), 0, 1};
        features_add(&window, a, 360, 0, (int64_t)i * 50000);
    }
    assert(features_snapshot(&window, &snapshot));
    assert(snapshot.motion_var == 32767 && snapshot.pitch == 18000);
    puts("PASS: known XYZ population variance, scaling and range saturation");
}

static void circular_roll(void)
{
    feature_window_t window;
    feature_snapshot_t snapshot;
    features_reset(&window);
    for (int i = 0; i < FEATURE_SAMPLES; ++i)
        features_add(&window, FLAT, 0, i % 2 ? -179 : 179, (int64_t)i * 50000);
    assert(features_snapshot(&window, &snapshot));
    assert(abs(snapshot.roll) > 17900 && abs(snapshot.roll) <= 18000);

    features_reset(&window);
    for (int i = 0; i < FEATURE_SAMPLES; ++i)
        features_add(&window, FLAT, 0, (float)(i * 360.0 / FEATURE_SAMPLES), (int64_t)i * 50000);
    assert(!features_snapshot(&window, &snapshot));
    puts("PASS: roll wrapping around +/-180 degrees and undefined circular mean rejection");
}

static void invalid_samples_and_timing(void)
{
    feature_window_t window;
    feature_snapshot_t snapshot = flat_window(&window, 50000);
    float bad[3] = {NAN, 0, 1};
    assert(!features_add(&window, bad, 0, 0, 5050000));
    assert(window.samples == 0 && !features_snapshot(&window, &snapshot));
    features_add(&window, FLAT, 0, 0, 5050000);
    assert(window.samples == 1);
    assert(!features_add(&window, FLAT, INFINITY, 0, 5100000));
    assert(window.samples == 0);
    features_add(&window, FLAT, 0, 0, 5100000);
    assert(!features_add(&window, FLAT, 0, NAN, 5150000));
    assert(window.samples == 0);

    snapshot = flat_window(&window, 50000);
    assert(!features_add(&window, FLAT, 0, 0, 5000000));
    assert(window.samples == 0); /* duplicate */
    snapshot = flat_window(&window, 50000);
    assert(!features_add(&window, FLAT, 0, 0, 4999999));
    assert(window.samples == 0); /* reversed */
    snapshot = flat_window(&window, 50000);
    assert(!features_add(&window, FLAT, 0, 0, 5075001));
    assert(window.samples == 0); /* missed sample */
    snapshot = flat_window(&window, 50000);
    assert(features_add(&window, FLAT, 0, 0, 5075000)); /* exact limit accepted */
    assert(!features_add(&window, FLAT, 0, 0, -1));
    assert(window.samples == 0);

    flat_window(&window, 49000); /* inclusive 4.9 s boundary */
    flat_window(&window, 51000); /* inclusive 5.1 s boundary */
    for (int k = 0; k < 2; ++k) {
        features_reset(&window);
        int64_t step = k ? 51001 : 48999;
        for (int i = 0; i < FEATURE_SAMPLES; ++i)
            features_add(&window, FLAT, 0, 0, (int64_t)i * step);
        assert(!features_snapshot(&window, &snapshot));
    }
    features_reset(NULL);
    assert(!features_add(NULL, FLAT, 0, 0, 0));
    assert(!features_add(&window, NULL, 0, 0, 0));
    assert(window.samples == 0);
    assert(!features_snapshot(NULL, &snapshot));
    assert(!features_snapshot(&window, NULL));
    puts("PASS: NaN/Inf, duplicate/reversed time, gaps and actual 4.9..5.1 s span");
}

static void json_validation(void)
{
    feature_window_t window;
    feature_snapshot_t snapshot = flat_window(&window, 50000);
    char json[1024];
    const char *sid = "a1b2c3D4E5F6";
    const char *epoch = "19700101T000000Z";
    assert(features_bench_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    const char *expected = "{\"services\":[{\"service_id\":\"posture\",\"properties\":{"
        "\"ts\":0,\"session_id\":\"a1b2c3D4E5F6\",\"posture_class\":3,"
        "\"bad_duration_s\":0,\"pitch\":1225,\"roll\":-350,\"motion_var\":0,"
        "\"battery\":255,\"fw_ver\":\"0.2.0-bench\",\"trigger\":2,\"ts_valid\":1},"
        "\"event_time\":\"19700101T000000Z\"}]}";
    assert(strcmp(json, expected) == 0 && strlen(json) < 1024);
    size_t needed = strlen(json) + 1;
    assert(features_bench_json(json, needed, &snapshot, sid, 0, epoch));
    assert(!features_bench_json(json, needed - 1, &snapshot, sid, 0, epoch));
    assert(json[0] == '\0');
    char tiny[2] = {'x', 'x'};
    assert(!features_bench_json(tiny, sizeof(tiny), &snapshot, sid, 0, epoch) && tiny[0] == '\0');
    assert(!features_bench_json(NULL, 0, &snapshot, sid, 0, epoch));
    assert(!features_bench_json(json, 0, &snapshot, sid, 0, epoch));

    assert(!features_bench_json(json, sizeof(json), &snapshot, "short", 0, epoch));
    assert(!features_bench_json(json, sizeof(json), &snapshot, "a1b2c3d4e5f67", 0, epoch));
    assert(!features_bench_json(json, sizeof(json), &snapshot, "a1b2c3d4e5fz", 0, epoch));
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, -1, epoch));
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, (int64_t)INT32_MAX + 1, epoch));
    assert(features_bench_json(json, sizeof(json), &snapshot, sid, INT32_MAX, "20380119T031407Z"));
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, 0, "19700101T000001Z"));
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, 0, "19701301T000000Z"));
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, 0, "19700101T000000"));
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, 0, "19700101T000000Zx"));
    assert(features_bench_json(json, sizeof(json), &snapshot, sid, 951782400, "20000229T000000Z"));
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, 951782400, "20010229T000000Z"));
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, 0, "19700101t000000Z"));
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, 0, NULL));

    snapshot.pitch = 18001;
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    snapshot.pitch = -18000;
    snapshot.roll = 18001;
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    snapshot.roll = 18000;
    snapshot.motion_var = 32768;
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    snapshot.motion_var = -1;
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    snapshot.motion_var = 32767;
    assert(features_bench_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    snapshot.variance_g2 = NAN;
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    snapshot.variance_g2 = 0;
    snapshot.samples = 100;
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    snapshot.samples = 101;
    snapshot.last_us = 4899999;
    assert(!features_bench_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    puts("PASS: complete bench JSON, integer/time/session validation and buffer truncation");
}

int main(void)
{
    stationary_and_sliding();
    known_variance_and_clamping();
    circular_roll();
    invalid_samples_and_timing();
    json_validation();
    return 0;
}
