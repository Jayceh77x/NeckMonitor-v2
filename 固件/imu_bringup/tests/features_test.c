#include "test_check.h"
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
    assert(features_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    const char *expected = "{\"services\":[{\"service_id\":\"posture\",\"properties\":{"
        "\"ts\":0,\"session_id\":\"a1b2c3D4E5F6\",\"posture_class\":3,"
        "\"bad_duration_s\":0,\"pitch\":1225,\"roll\":-350,\"motion_var\":0,"
        "\"battery\":255,\"fw_ver\":\"" FEATURE_FW "\",\"trigger\":2,\"ts_valid\":1},"
        "\"event_time\":\"19700101T000000Z\"}]}";
    assert(strcmp(json, expected) == 0 && strlen(json) < 1024);
    size_t needed = strlen(json) + 1;
    assert(features_json(json, needed, &snapshot, sid, 0, epoch));
    assert(!features_json(json, needed - 1, &snapshot, sid, 0, epoch));
    assert(json[0] == '\0');
    char tiny[2] = {'x', 'x'};
    assert(!features_json(tiny, sizeof(tiny), &snapshot, sid, 0, epoch) && tiny[0] == '\0');
    assert(!features_json(NULL, 0, &snapshot, sid, 0, epoch));
    assert(!features_json(json, 0, &snapshot, sid, 0, epoch));

    assert(!features_json(json, sizeof(json), &snapshot, "short", 0, epoch));
    assert(!features_json(json, sizeof(json), &snapshot, "a1b2c3d4e5f67", 0, epoch));
    assert(!features_json(json, sizeof(json), &snapshot, "a1b2c3d4e5fz", 0, epoch));
    assert(!features_json(json, sizeof(json), &snapshot, sid, -1, epoch));
    assert(!features_json(json, sizeof(json), &snapshot, sid, (int64_t)INT32_MAX + 1, epoch));
    assert(features_json(json, sizeof(json), &snapshot, sid, INT32_MAX, "20380119T031407Z"));
    assert(!features_json(json, sizeof(json), &snapshot, sid, 0, "19700101T000001Z"));
    assert(!features_json(json, sizeof(json), &snapshot, sid, 0, "19701301T000000Z"));
    assert(!features_json(json, sizeof(json), &snapshot, sid, 0, "19700101T000000"));
    assert(!features_json(json, sizeof(json), &snapshot, sid, 0, "19700101T000000Zx"));
    assert(features_json(json, sizeof(json), &snapshot, sid, 951782400, "20000229T000000Z"));
    assert(!features_json(json, sizeof(json), &snapshot, sid, 951782400, "20010229T000000Z"));
    assert(!features_json(json, sizeof(json), &snapshot, sid, 0, "19700101t000000Z"));
    assert(!features_json(json, sizeof(json), &snapshot, sid, 0, NULL));

    snapshot.pitch = 18001;
    assert(!features_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    snapshot.pitch = -18000;
    snapshot.roll = 18001;
    assert(!features_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    snapshot.roll = 18000;
    snapshot.motion_var = 32768;
    assert(!features_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    snapshot.motion_var = -1;
    assert(!features_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    snapshot.motion_var = 32767;
    assert(features_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    snapshot.variance_g2 = NAN;
    assert(!features_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    snapshot.variance_g2 = 0;
    snapshot.samples = 100;
    assert(!features_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    snapshot.samples = 101;
    snapshot.last_us = 4899999;
    assert(!features_json(json, sizeof(json), &snapshot, sid, 0, epoch));
    puts("PASS: complete bench JSON, integer/time/session validation and buffer truncation");
}

static void degraded_time_and_rate_limit(void)
{
    feature_window_t window;
    feature_snapshot_t snapshot = flat_window(&window, 50000);
    snapshot.ts_valid = 0;
    char json[1024];
    const char *session = "a1b2c3D4E5F6";
    assert(features_json_status(json, sizeof(json), &snapshot, session, 0, NULL));
    assert(strstr(json, "\"ts_valid\":0") && !strstr(json, "event_time"));
    assert(!features_json_status(json, sizeof(json), &snapshot, session, 0, "19700101T000000Z"));
    snapshot.ts_valid = 1;
    assert(!features_json_status(json, sizeof(json), &snapshot, session, 0, NULL));
    assert(features_json_status(json, sizeof(json), &snapshot, session, 0, "19700101T000000Z"));
    assert(strstr(json, "\"ts_valid\":1") && strstr(json, "\"event_time\""));

    assert(!wear_rate_limited(900, 1000, 0, 0));
    assert(wear_rate_limited(1000, 1000, 0, 0));
    assert(wear_rate_limited(1001, 1000, 0, 0));
    assert(!wear_rate_limited(1060, 1000, 0, 0));
    assert(wear_rate_limited(0, 0, 2000000, 1000000));
    assert(!wear_rate_limited(0, 0, 61000000, 1000000));
    assert(!wear_rate_limited(0, 0, 500000, 1000000));
    puts("PASS: ts_valid=0 omits event_time and rollback cannot pin the 60 s rate limit");
}

static unsigned advance(wear_tracker_t *t, feature_window_t *w, float roll, int64_t us,
                        wear_event_t out[2])
{
    feature_snapshot_t s;
    if (!features_add(w, FLAT, 12.25f, roll, us)) return 0;
    assert(features_snapshot(w, &s));
    return wear_step(t, w, &s, 1797178109 + us / 1000000, out);
}

static void wear_test(void)
{
    feature_window_t w;
    feature_snapshot_t s = flat_window(&w, 50000);
    wear_tracker_t t;
    wear_event_t e[2];
    s.roll = 1100;
    assert(!wear_begin(&t, &w, &s, 1797178109, e));
    s.roll = -350;
    assert(wear_begin(&t, &w, &s, 1797178109, e));
    assert(e[0].data.posture_class == 0 && !e[0].data.bad_duration_s);
    // Brief tilt, then stable upright. No heartbeat for uneventful minutes.
    for (int i = 1; i <= 1300; ++i)
        assert(!advance(&t, &w, i < 21 ? -30.0f : -3.5f, 5000000 + i*50000, e));
    int64_t us = 70000000;
    unsigned reports = 0, total = 0;
    for (int i = 0; i < 1300; ++i) {
        unsigned n = advance(&t, &w, -23.5f, us += 50000, e);
        if (!n) continue;
        assert(n == 1 && e[0].data.posture_class == 1);
        assert(e[0].data.pitch == 2000 && e[0].data.roll == 0 && e[0].data.trigger == 1);
        assert(e[0].data.bad_duration_s == (reports == 0 ? 2 : 60));
        ++reports;
        total += e[0].data.bad_duration_s;
    }
    assert(reports == 2 && total == 62);
    // Manual sync consumes only unsent seconds. It must not duplicate the timer.
    assert(wear_sync(&t, 1797178244, e) && e[0].data.trigger == 2);
    assert(e[0].data.bad_duration_s == 2);
    assert(wear_sync(&t, 1797178244, e) && !e[0].data.bad_duration_s);
    for (int i = 0; i < 102; ++i) assert(!advance(&t, &w, -17.5f, us += 50000, e));
    assert(t.state == 1); // hysteresis at 14 degrees
    int transitions = 0;
    for (int i = 0; i < 200; ++i) {
        unsigned n = advance(&t, &w, i < 100 ? -43.5f : -3.5f, us += 50000, e);
        if (!n) continue;
        assert(n == 2 && e[0].unix_s < e[1].unix_s);
        assert(e[0].data.posture_class == transitions + 1);
        assert(e[0].data.bad_duration_s > 0);
        assert(e[1].data.posture_class == (transitions == 0 ? 2 : 0));
        assert(e[1].data.bad_duration_s == (transitions == 0 ? 2 : 0));
        ++transitions;
    }
    assert(transitions == 2);
    assert(wear_end(&t, 1797178260, e) == 1 && e[0].data.posture_class == 3);
    assert(!wear_end(&t, 1797178261, e));
    // Crossing -180: -175 to +165 corresponds to +20 degree flexion.
    features_reset(&w);
    for (int i = 0; i <= 100; ++i) features_add(&w, FLAT, 12.25f, -175, i*50000);
    assert(features_snapshot(&w, &s) && wear_begin(&t, &w, &s, 1797178109, e));
    us = 5000000;
    for (int i = 0; i < 40; ++i) assert(!advance(&t, &w, 165, us += 50000, e));
    us += 10000000;
    for (int i = 0; i < 135; ++i) assert(!advance(&t, &w, 165, us += 50000, e));
    for (int i = 0; i < 50; ++i) advance(&t, &w, 165, us += 50000, e);
    assert(t.state == 1 && t.last_match.data.pitch == 2000);
    assert(wear_end(&t, 1797178145, e) == 2);
    assert(e[0].data.bad_duration_s == 2 && e[1].data.posture_class == 3);
    char json[1024];
    assert(features_json(json, sizeof(json), &e[0].data, "a1b2c3d4e5f6", 0, "19700101T000000Z"));
    assert(strstr(json, "\"posture_class\":1,\"bad_duration_s\":2,\"pitch\":2000"));
    e[0].data.bad_duration_s = 61;
    assert(!features_json(json, sizeof(json), &e[0].data, "a1b2c3d4e5f6", 0, "19700101T000000Z"));
    puts("PASS: wear/tilt/recovery, interval, deltas, manual sync, hysteresis, seam, dropout and end");
}

static void alternating_grades(void)
{
    feature_window_t w;
    feature_snapshot_t s = flat_window(&w, 50000);
    wear_tracker_t t;
    wear_event_t e[2];
    assert(wear_begin(&t, &w, &s, 1797178109, e));
    int total = 0, changes = 0;
    int64_t us = 5000000, first = 0;
    // Alternate every 5.8 s for 30 transitions. The trailing median
    // delays the first entry, so measure from the first bad candidate.
    for (int i = 0; i < 31 * 116; ++i) {
        int before = t.state;
        unsigned n = advance(&t, &w, (i / 116) % 2 ? -43.5f : -23.5f, us += 50000, e);
        if (!first && t.candidate) first = us;
        if (before && before != t.state) ++changes;
        for (unsigned j = 0; j < n; ++j) {
            assert(e[j].data.bad_duration_s >= 0 && e[j].data.bad_duration_s <= 60);
            total += e[j].data.bad_duration_s;
        }
    }
    unsigned n = wear_end(&t, 1797178400, e);
    for (unsigned j = 0; j < n; ++j) total += e[j].data.bad_duration_s;
    assert(changes == 30 && first && total == (us - first) / 1000000);
    puts("PASS: 30 bad grade changes preserve fractional seconds");
}

static bool reject_events(void *context, wear_event_t events[], unsigned count)
{
    (void)context;
    (void)events;
    (void)count;
    return false;
}

static bool accept_events(void *context, wear_event_t events[], unsigned count)
{
    (void)context;
    (void)events;
    return count > 0;
}

static void rejected_event_rolls_back(void)
{
    wear_tracker_t tracker = {
        .neutral_roll = 2000,
        .state = 1,
        .candidate = 1,
        .last_us = INT64_C(5000000),
        .remainder_us = INT64_C(60000000),
        .last_match = {.unix_s = 1797178109, .data = {.posture_class = 1}},
    };
    feature_window_t window = {.samples = FEATURE_SAMPLES};
    feature_snapshot_t snapshot = {.samples = FEATURE_SAMPLES, .last_us = 5050000};
    wear_event_t events[2];
    unsigned n = wear_step_checked(&tracker, &window, &snapshot, 1797178110,
                                   events, reject_events, NULL);
    assert(!n && tracker.state == 1 && tracker.candidate == 1);
    assert(tracker.last_us == 5000000 && tracker.remainder_us == 60000000);
    assert(tracker.last_match.unix_s == 1797178109);
    n = wear_step_checked(&tracker, &window, &snapshot, 1797178110,
                          events, accept_events, NULL);
    assert(n == 1 && events[0].data.bad_duration_s == 60);

    feature_snapshot_t initial = flat_window(&window, 50000);
    wear_tracker_t before = {0};
    tracker = before;
    assert(!wear_begin_checked(&tracker, &window, &initial, 1797178109,
                               events, reject_events, NULL));
    assert(!tracker.state && !tracker.remainder_us && !tracker.last_us);
    puts("PASS: rejected begin/step preserve tracker state and accepted step still commits");
}

static void bounded_removal(void)
{
    int64_t since = 0;
    assert(!wear_removal_update(&since, false, false, 1000000));
    assert(!since);
    assert(!wear_removal_update(&since, true, false, 1000000));
    assert(since == 1000000);
    assert(!wear_removal_update(&since, false, false, 30999999));
    assert(wear_removal_update(&since, false, false, 31000000));
    assert(wear_removal_update(&since, false, false, 32000000));
    since = 0;
    assert(!wear_removal_update(&since, true, false, 1000000));
    assert(!wear_removal_update(&since, false, true, 2000000));
    assert(!since && !wear_removal_update(&since, false, false, 32000000));
    puts("PASS: non-desk removal is bounded and renewed wear cancels the pending end");
}

static void restored_boot_timing(void)
{
    wear_tracker_t restored = {
        .state = 1,
        .candidate = 1,
        .last_us = INT64_C(900000000),
        .remainder_us = INT64_C(25000000),
    };
    int64_t removal_us = INT64_C(500000000);
    wear_restore_boot_timing(&restored, &removal_us);
    assert(restored.last_us == -1 && !removal_us);
    assert(restored.state == 1 && restored.candidate == 1);
    assert(restored.remainder_us == 25000000);

    feature_window_t window = {.samples = FEATURE_SAMPLES};
    feature_snapshot_t snapshot = {.samples = FEATURE_SAMPLES, .last_us = 1000000};
    wear_event_t events[2];
    (void)wear_step(&restored, &window, &snapshot, 1797178109, events);
    assert(restored.last_us == 1000000);
    puts("PASS: restored boot-relative clocks are invalidated without losing posture or remainder");
}

static void continuous_sampling_and_long_end(void)
{
    feature_window_t window;
    feature_snapshot_t snapshot = flat_window(&window, 50000);
    wear_tracker_t every, scheduled;
    wear_event_t events[2];
    assert(wear_begin(&every, &window, &snapshot, 1797178109, events));
    assert(wear_begin(&scheduled, &window, &snapshot, 1797178109, events));
    int every_total = 0, scheduled_total = 0;
    int64_t us = 5000000;
    for (int i = 1; i <= 240; ++i) {
        assert(features_add(&window, FLAT, 12.25f, -23.5f, us += 50000));
        assert(features_snapshot(&window, &snapshot));
        unsigned n = wear_step(&every, &window, &snapshot, 1797178109 + us / 1000000, events);
        for (unsigned j = 0; j < n; ++j) every_total += events[j].data.bad_duration_s;
        if (i % 12 == 0) {
            n = wear_step(&scheduled, &window, &snapshot, 1797178109 + us / 1000000, events);
            for (unsigned j = 0; j < n; ++j) scheduled_total += events[j].data.bad_duration_s;
        }
    }
    unsigned n = wear_end(&every, 1797178200, events);
    for (unsigned j = 0; j < n; ++j) every_total += events[j].data.bad_duration_s;
    n = wear_end(&scheduled, 1797178200, events);
    for (unsigned j = 0; j < n; ++j) scheduled_total += events[j].data.bad_duration_s;
    assert(every_total > 0 && scheduled_total == every_total);

    wear_tracker_t end = {
        .state = 1,
        .candidate = 1,
        .remainder_us = INT64_C(61900000),
        .last_match = {.data = {.posture_class = 1, .trigger = 1}},
    };
    int total = 0, ends = 0;
    for (unsigned call = 0; call < 4; ++call) {
        n = wear_end(&end, 1797178201 + call, events);
        if (!n) break;
        for (unsigned j = 0; j < n; ++j) {
            total += events[j].data.bad_duration_s;
            ends += events[j].data.posture_class == 3;
        }
    }
    assert(total == 61 && ends == 1 && end.state == 3);
    assert(end.remainder_us == 900000);
    puts("PASS: continuous 20 Hz sampling under 600 ms scheduling and 61.9 s end settlement");
}

static void automatic_wear_cycle(void)
{
    feature_window_t window;
    feature_snapshot_t s;
    wear_tracker_t wear;
    wear_event_t out[2];
    features_reset(&window);
    assert(wear_position(NULL, NULL) == WEAR_MOVING);
    int step = 0;
    const int64_t epoch = 1797178109;
    unsigned starts = 0, ends = 0, downs = 0, recoveries = 0;
    int seconds = 0;
    bool active = false;
    // Leave on desk, briefly pick up, set back down, wear, flex, recover,
    // put back and leave alone. No manual start/end, no cloud side effects.
    const int roll[] = {0, 60, 0, 83, 58, 83, 0, 0};
    const int frames[] = {160, 50, 180, 240, 200, 200, 140, 180};
    for (unsigned group = 0; group < sizeof(roll)/sizeof(*roll); ++group) {
        for (int i = 0; i < frames[group]; ++i) {
            int64_t now = (++step) * INT64_C(50000);
            int64_t ts = epoch + now/1000000;
            double a = roll[group]*0.01745329252;
            float acc[] = {0, (float)sin(a), (float)cos(a)};
            if (!features_add(&window, acc, 0, roll[group], now)) continue;
            assert(features_snapshot(&window, &s));
            wear_position_t pos = wear_position(&window, &s);
            if (!active && pos == WEAR_AWAY && wear_begin(&wear, &window, &s, ts, out)) {
                assert(group == 3 && !out[0].data.posture_class);
                ++starts;
                active = true;
            } else if (active && pos == WEAR_REST) {
                assert(group == 6 && wear_end(&wear, ts, out) == 1);
                assert(out[0].data.posture_class == 3);
                ++ends;
                active = false;
            } else if (active && (pos == WEAR_RETURNING || wear_handling(&wear, &window))) {
                wear_pause(&wear);
            } else if (active) {
                unsigned n = wear_step(&wear, &window, &s, ts, out);
                for (unsigned j = 0; j < n; ++j) {
                    if (out[j].data.posture_class == 0) ++recoveries;
                    else {
                        assert(out[j].data.posture_class == 1 && out[j].data.pitch == 2500);
                        ++downs;
                        seconds += out[j].data.bad_duration_s;
                    }
                }
            }
        }
    }
    assert(starts == 1 && ends == 1 && !active && downs == 2 && recoveries == 1);
    assert(seconds >= 9 && seconds <= 10);
    puts("PASS: automatic pickup, short handling rejection, flexion, recovery, removal and idle");
}

static void removal_noise(void)
{
    feature_window_t w;
    feature_snapshot_t s;
    wear_tracker_t wear;
    wear_event_t out[2];
    features_reset(&w);
    // Reproduce the angle ranges from the USB test: an 80-degree handling
    // excursion, then vibration around -7 degrees while settling on the desk.
    unsigned stops = 0;
    for (int i = 0; i <= 490; ++i) {
        float roll = i <= 100 ? 73 : i < 160 ? -20 : i < 385 ? -7+(i%2 ? 1 : -1) : -7;
        double a = roll*0.01745329252;
        float acc[] = {0, (float)sin(a), (float)cos(a)};
        if (!features_add(&w, acc, 0, roll, i*INT64_C(50000))) continue;
        assert(features_snapshot(&w, &s));
        if (i == 100) {
            assert(wear_begin(&wear, &w, &s, 1797178109, out));
            continue;
        }
        wear_position_t pos = wear_position(&w, &s);
        if (pos == WEAR_REST) {
            assert(i > 380);
            stops += wear_end(&wear, 1797178109+i/20, out);
        } else if (pos == WEAR_RETURNING || wear_handling(&wear, &w)) {
            wear_pause(&wear);
        } else {
            assert(!wear_step(&wear, &w, &s, 1797178109+i/20, out));
        }
    }
    assert(stops == 1 && out[0].data.posture_class == 3 && !out[0].data.bad_duration_s);
    puts("PASS: synthetic handling and vibrating desk do not add bad seconds");
}

static void desk_return(void)
{
    feature_window_t w;
    feature_snapshot_t s;
    for (int test = 0; test < 5; ++test) {
        features_reset(&w);
        for (int i = 0; i < FEATURE_SAMPLES; ++i) {
            float sign = i % 2 ? 1 : -1;
            // A stable desk with high-frequency vibration vs. a moving
            // board, an intermediate orientation, walking and a late return.
            float roll = test == 2 ? 21 : test == 4 && i < 80 ? 60 : 14;
            roll += (test == 1 ? 0.8f : 0.2f)*sign;
            float acc[] = {sign*(test == 3 ? 0.06f : 0.012f), 0.24f, 0.97f};
            features_add(&w, acc, 0, roll, i*INT64_C(50000));
        }
        assert(features_snapshot(&w, &s));
        assert(s.variance_g2 > 0.00005);
        assert(wear_position(&w, &s) ==
               (test == 0 ? WEAR_REST : test == 2 ? WEAR_MOVING : WEAR_RETURNING));
    }
    puts("PASS: stable desk return with vibration, no removal on motion or short returns");
}

int main(void)
{
    stationary_and_sliding();
    known_variance_and_clamping();
    circular_roll();
    invalid_samples_and_timing();
    json_validation();
    degraded_time_and_rate_limit();
    wear_test();
    rejected_event_rolls_back();
    bounded_removal();
    restored_boot_timing();
    alternating_grades();
    continuous_sampling_and_long_end();
    automatic_wear_cycle();
    removal_noise();
    desk_return();
    return 0;
}
