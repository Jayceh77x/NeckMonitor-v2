#include "features.h"

#include <inttypes.h>
#include <limits.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

#define WINDOW_MIN_US INT64_C(4900000)
#define WINDOW_MAX_US INT64_C(5100000)
#define SAMPLE_GAP_MAX_US INT64_C(75000)
#define DEG_TO_RAD 0.017453292519943295769
#define RAD_TO_DEG 57.295779513082320877

static bool valid_span(int64_t first, int64_t last)
{
    return first >= 0 && last >= first &&
           last - first >= WINDOW_MIN_US && last - first <= WINDOW_MAX_US;
}

static int scaled_angle(double degrees)
{
    if (degrees >= 180.0) return 18000;
    if (degrees <= -180.0) return -18000;
    return (int)lround(degrees * 100.0);
}

void features_reset(feature_window_t *window)
{
    if (window) memset(window, 0, sizeof(*window));
}

bool features_add(feature_window_t *window, const float acc[3],
                  float pitch_deg, float roll_deg, int64_t now_us)
{
    if (!window) return false;
    if (!acc || window->next >= FEATURE_SAMPLES ||
        window->samples > FEATURE_SAMPLES || now_us < 0 ||
        !isfinite(pitch_deg) || !isfinite(roll_deg) ||
        !isfinite(acc[0]) || !isfinite(acc[1]) || !isfinite(acc[2])) {
        features_reset(window);
        return false;
    }
    if (window->samples) {
        unsigned previous = (window->next + FEATURE_SAMPLES - 1) % FEATURE_SAMPLES;
        int64_t last_us = window->uptime_us[previous];
        if (last_us < 0 || now_us <= last_us ||
            now_us - last_us > SAMPLE_GAP_MAX_US) {
            features_reset(window);
            return false;
        }
    }

    unsigned at = window->next;
    for (unsigned axis = 0; axis < 3; ++axis) window->acc_g[at][axis] = acc[axis];
    window->pitch_deg[at] = pitch_deg;
    window->roll_deg[at] = roll_deg;
    window->uptime_us[at] = now_us;
    window->next = (at + 1) % FEATURE_SAMPLES;
    if (window->samples < FEATURE_SAMPLES) ++window->samples;
    return window->samples == FEATURE_SAMPLES &&
           valid_span(window->uptime_us[window->next], now_us);
}

bool features_snapshot(const feature_window_t *window, feature_snapshot_t *out)
{
    if (!window || !out || window->samples != FEATURE_SAMPLES ||
        window->next >= FEATURE_SAMPLES) return false;

    unsigned oldest = window->next;
    unsigned newest = (window->next + FEATURE_SAMPLES - 1) % FEATURE_SAMPLES;
    if (!valid_span(window->uptime_us[oldest], window->uptime_us[newest])) return false;

    double mean[3] = {0}, m2[3] = {0};
    double pitch_mean = 0, roll_sin = 0, roll_cos = 0;
    int64_t previous_us = window->uptime_us[oldest];
    for (unsigned n = 0; n < FEATURE_SAMPLES; ++n) {
        unsigned at = (oldest + n) % FEATURE_SAMPLES;
        int64_t current_us = window->uptime_us[at];
        if (current_us < 0 || (n && (current_us <= previous_us ||
                                   current_us - previous_us > SAMPLE_GAP_MAX_US))) return false;
        previous_us = current_us;
        if (!isfinite(window->pitch_deg[at]) || !isfinite(window->roll_deg[at])) return false;
        pitch_mean += ((double)window->pitch_deg[at] - pitch_mean) / (n + 1);
        double radians = (double)window->roll_deg[at] * DEG_TO_RAD;
        roll_sin += sin(radians);
        roll_cos += cos(radians);
        for (unsigned axis = 0; axis < 3; ++axis) {
            double value = window->acc_g[at][axis];
            if (!isfinite(value)) return false;
            double delta = value - mean[axis];
            mean[axis] += delta / (n + 1);
            m2[axis] += delta * (value - mean[axis]);
        }
    }
    /* Near-zero resultant has no defined circular direction. */
    if (hypot(roll_sin, roll_cos) <= 1e-8 * FEATURE_SAMPLES) return false;
    double variance = (m2[0] + m2[1] + m2[2]) / FEATURE_SAMPLES;
    if (!isfinite(variance)) return false;
    if (variance < 0) variance = 0; /* Defend against floating-point roundoff. */

    feature_snapshot_t result = {
        .samples = FEATURE_SAMPLES,
        .first_us = window->uptime_us[oldest],
        .last_us = window->uptime_us[newest],
        .variance_g2 = variance,
        .pitch = scaled_angle(pitch_mean),
        .roll = scaled_angle(atan2(roll_sin, roll_cos) * RAD_TO_DEG),
        .motion_var = variance * 10000.0 >= 32767.0 ? 32767 : (int)lround(variance * 10000.0),
    };
    *out = result;
    return true;
}

static bool valid_hex_session(const char *session_id)
{
    if (!session_id) return false;
    for (unsigned i = 0; i < 12; ++i) {
        char c = session_id[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') ||
              (c >= 'A' && c <= 'F'))) return false;
    }
    return session_id[12] == '\0';
}

static bool valid_event_time(const char *event_time, int64_t unix_s)
{
    if (!event_time) return false;
    for (unsigned i = 0; i < 16; ++i) {
        char c = event_time[i];
        if (i == 8 ? c != 'T' : i == 15 ? c != 'Z' : c < '0' || c > '9') return false;
    }
    if (event_time[16] != '\0') return false;
    time_t epoch = (time_t)unix_s;
    if ((int64_t)epoch != unix_s) return false;
    struct tm *utc = gmtime(&epoch);
    if (!utc) return false;
    char expected[17];
    if (strftime(expected, sizeof(expected), "%Y%m%dT%H%M%SZ", utc) != 16) return false;
    return strcmp(expected, event_time) == 0;
}

bool features_bench_json(char *out, size_t capacity,
                         const feature_snapshot_t *snapshot,
                         const char session_id[13], int64_t unix_s,
                         const char *event_time)
{
    if (!out || !capacity) return false;
    out[0] = '\0';
    if (!snapshot || snapshot->samples != FEATURE_SAMPLES ||
        !valid_span(snapshot->first_us, snapshot->last_us) ||
        !isfinite(snapshot->variance_g2) || snapshot->variance_g2 < 0 ||
        snapshot->pitch < -18000 || snapshot->pitch > 18000 ||
        snapshot->roll < -18000 || snapshot->roll > 18000 ||
        snapshot->motion_var < 0 || snapshot->motion_var > 32767 ||
        unix_s < 0 || unix_s > INT32_MAX || !valid_hex_session(session_id) ||
        !valid_event_time(event_time, unix_s)) return false;

    int written = snprintf(out, capacity,
        "{\"services\":[{\"service_id\":\"posture\",\"properties\":{"
        "\"ts\":%" PRId64 ",\"session_id\":\"%s\",\"posture_class\":3,"
        "\"bad_duration_s\":0,\"pitch\":%d,\"roll\":%d,\"motion_var\":%d,"
        "\"battery\":255,\"fw_ver\":\"0.2.0-bench\",\"trigger\":2,\"ts_valid\":1},"
        "\"event_time\":\"%s\"}]}",
        unix_s, session_id, snapshot->pitch, snapshot->roll,
        snapshot->motion_var, event_time);
    if (written < 0 || (size_t)written >= capacity || written >= 1024) {
        out[0] = '\0';
        return false;
    }
    return true;
}
