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
        .posture_class = 3, .trigger = 2,
    };
    *out = result;
    return true;
}

/* Signed hundredths of a degree. Unwrap before taking the median so that
 * crossing the sensor's -180/+180 seam cannot look like a large head tilt. */
static int wrap(int deg100)
{
    if (deg100 > 18000) return deg100 - 36000;
    if (deg100 < -18000) return deg100 + 36000;
    return deg100;
}

static int median(int *v, unsigned n)
{
    for (unsigned i = 1; i < n; ++i) {
        int x = v[i];
        unsigned j = i;
        while (j && v[j - 1] > x) {
            v[j] = v[j - 1];
            --j;
        }
        v[j] = x;
    }
    return v[n / 2];
}

wear_position_t wear_position(const feature_window_t *window, const feature_snapshot_t *s)
{
    if (!window || !s || window->samples != FEATURE_SAMPLES ||
        window->next >= FEATURE_SAMPLES || s->samples != FEATURE_SAMPLES ||
        !valid_span(s->first_us, s->last_us)) return WEAR_MOVING;
    // This sensor is fixed to the PCB. Launching from a flat desk gives us
    // a repeatable reference without assuming that a still person is absent.
    bool away = true, rest = true, returning = true, near_desk = true;
    float p_min = 180, p_max = -180, r_min = 180, r_max = -180;
    for (unsigned i = 0; i < FEATURE_SAMPLES; ++i) {
        unsigned k = (window->next + i) % FEATURE_SAMPLES;
        float p = window->pitch_deg[k], r = window->roll_deg[k];
        if (!isfinite(p) || !isfinite(r)) return WEAR_MOVING;
        float distance2 = p*p + r*r;
        if (distance2 < 25.0f*25.0f) away = false;
        if (fabsf(p) > 12 || fabsf(r) > 12) rest = false;
        if (distance2 > 17.0f*17.0f) {
            near_desk = false;
            if (i >= FEATURE_SAMPLES - 5) returning = false;
        }
        if (p < p_min) p_min = p;
        if (p > p_max) p_max = p;
        if (r < r_min) r_min = r;
        if (r > r_max) r_max = r;
    }
    // Pause on proximity alone. Waiting for all vibration to subside before
    // pausing made the act of taking the device off look like sustained flexion.
    if (rest && s->variance_g2 < 0.000050) return WEAR_REST;
    // A vibrating desk can exceed the old criterion even with a stationary
    // orientation. Require the entire window to stay near the calibrated
    // pose with sub-degree variation on both filtered axes. No timeout alone.
    if (near_desk && p_max - p_min < 1.0f && r_max - r_min < 1.0f &&
        s->variance_g2 < 0.0005) return WEAR_REST;
    if (returning) return WEAR_RETURNING;
    return away ? WEAR_AWAY : WEAR_MOVING;
}

bool wear_handling(const wear_tracker_t *t, const feature_window_t *window)
{
    unsigned last = (window->next + FEATURE_SAMPLES - 1) % FEATURE_SAMPLES;
    // The offline pause experiment uses 75 deg of roll and a gravity-vector
    // cosine <= 0.5. This is a conservative exclusion, not proof of removal.
    int dr = wrap(t->neutral_roll - scaled_angle(window->roll_deg[last]));
    if (dr > -7500 && dr < 7500) return false;
    float dot = 0, mag2 = 0;
    for (unsigned i = 0; i < 3; ++i) {
        float g = window->acc_g[last][i];
        dot += t->neutral_g[i] * g;
        mag2 += g * g;
    }
    return mag2 < 0.85f*0.85f || mag2 > 1.15f*1.15f || dot <= 0.5f * sqrtf(mag2);
}

void wear_pause(wear_tracker_t *t)
{
    t->last_us = -1;
    t->candidate = t->state;
    t->candidate_us = 0;
}

bool wear_begin(wear_tracker_t *t, const feature_window_t *window,
                const feature_snapshot_t *s, int64_t unix_s, wear_event_t *initial)
{
    if (!t || !s || !window || !initial || unix_s <= 0 ||
        window->samples != FEATURE_SAMPLES || s->samples != FEATURE_SAMPLES) return false;
    int dr[FEATURE_SAMPLES], dp[FEATURE_SAMPLES];
    float g[3] = {0};
    for (unsigned i = 0; i < FEATURE_SAMPLES; ++i) {
        for (unsigned axis = 0; axis < 3; ++axis) g[axis] += window->acc_g[i][axis];
        dr[i] = wrap(scaled_angle(window->roll_deg[i]) - s->roll);
        dp[i] = wrap(scaled_angle(window->pitch_deg[i]) - s->pitch);
        if (dr[i] < -400 || dr[i] > 400 || dp[i] < -400 || dp[i] > 400) return false;
    }
    float norm = sqrtf(g[0]*g[0]+g[1]*g[1]+g[2]*g[2]);
    if (!isfinite(norm) || norm < FEATURE_SAMPLES * 0.85f || norm > FEATURE_SAMPLES * 1.15f) return false;
    *t = (wear_tracker_t){
        .neutral_g = {g[0]/norm, g[1]/norm, g[2]/norm},
        .neutral_roll = wrap(s->roll + median(dr, FEATURE_SAMPLES)),
        .neutral_pitch = s->pitch + median(dp, FEATURE_SAMPLES),
        .last_us = s->last_us,
    };
    *initial = (wear_event_t){.data = *s, .unix_s = unix_s};
    initial->data.posture_class = 0;
    initial->data.pitch = wrap(t->neutral_roll - s->roll);
    initial->data.roll = wrap(s->pitch - t->neutral_pitch);
    initial->data.trigger = 1;
    t->last_match = *initial;
    return true;
}

static int classify(int pitch, int previous)
{
    // Two degrees of release hysteresis at each experimental threshold.
    if (pitch >= (previous == 2 ? 3300 : 3500)) return 2;
    return pitch >= (previous ? 1300 : 1500) ? 1 : 0;
}

static wear_event_t delta(wear_tracker_t *t)
{
    wear_event_t event = t->last_match;
    int seconds = (int)(t->remainder_us / 1000000);
    event.data.bad_duration_s = seconds > 60 ? 60 : seconds;
    t->remainder_us -= event.data.bad_duration_s * INT64_C(1000000);
    return event;
}

unsigned wear_step(wear_tracker_t *t, const feature_window_t *window,
                   const feature_snapshot_t *s, int64_t unix_s, wear_event_t events[2])
{
    if (!t || !window || !s || !events || !unix_s || t->state == 3 ||
        s->last_us <= t->last_us || window->samples != FEATURE_SAMPLES) return 0;
    int64_t dt = t->last_us < 0 ? 0 : s->last_us - t->last_us;
    t->last_us = s->last_us;
    if (dt > 500000) {
        dt = 0;
        t->candidate = t->state;
        t->candidate_us = 0;
    }
    enum { N = 21 }; // trailing second at 20 Hz
    int forward[N], side[N];
    for (unsigned i = 0; i < N; ++i) {
        unsigned k = (window->next + FEATURE_SAMPLES - N + i) % FEATURE_SAMPLES;
        forward[i] = wrap(t->neutral_roll - scaled_angle(window->roll_deg[k]));
        side[i] = wrap(scaled_angle(window->pitch_deg[k]) - t->neutral_pitch);
    }
    wear_event_t current = {.data = *s, .unix_s = unix_s};
    current.data.pitch = median(forward, N);
    current.data.roll = median(side, N);
    current.data.trigger = 1;
    int next = classify(current.data.pitch, t->state);
    current.data.posture_class = next;
    // Both sides of a 1 <-> 2 boundary are already bad. Count the interval
    // crossing that boundary too, even if a candidate later bounces back.
    if (t->state && t->candidate && next) t->remainder_us += dt;
    const bool entering = t->candidate != next;
    t->candidate = next;
    if (entering) t->candidate_us = 0;
    else if (next != t->state) t->candidate_us += dt;
    unsigned n = 0;
    if (next != t->state) {
        if (t->candidate_us < 2000000) return 0;
        // The server counts seconds only on classes 1/2. Close the prior
        // segment at its last matching sample BEFORE sending recovery.
        // The confirmation interval belongs to the new grade. It has
        // already accrued above when both grades are non-zero.
        if (t->state && next) t->remainder_us -= t->candidate_us;
        if (t->state && t->remainder_us >= 1000000) events[n++] = delta(t);
        t->remainder_us = next ? t->remainder_us + t->candidate_us : 0;
        t->state = next;
        t->candidate_us = 0;
        t->last_match = current;
        events[n++] = delta(t);
    } else {
        t->last_match = current;
        if (t->remainder_us >= 60000000) events[n++] = delta(t);
    }
    return n;
}

bool wear_sync(wear_tracker_t *t, int64_t unix_s, wear_event_t *event)
{
    if (!t || !event || t->candidate != t->state || t->state == 3 || !unix_s) return false;
    *event = delta(t);
    event->data.trigger = 2;
    event->unix_s = unix_s;
    return true;
}

unsigned wear_end(wear_tracker_t *t, int64_t unix_s, wear_event_t events[2])
{
    if (!t || !events || t->state == 3 || !unix_s) return 0;
    unsigned n = 0;
    if (t->state && t->remainder_us >= 1000000) events[n++] = delta(t);
    t->state = 3;
    events[n] = t->last_match;
    events[n].data.posture_class = 3;
    events[n].data.bad_duration_s = 0;
    events[n].unix_s = unix_s;
    return n + 1;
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

bool features_json(char *out, size_t capacity,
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
        snapshot->posture_class < 0 || snapshot->posture_class > 3 ||
        snapshot->bad_duration_s < 0 || snapshot->bad_duration_s > 60 ||
        ((snapshot->posture_class == 0 || snapshot->posture_class == 3) && snapshot->bad_duration_s) ||
        (snapshot->trigger != 1 && snapshot->trigger != 2 && snapshot->trigger != 4) ||
        unix_s < 0 || unix_s > INT32_MAX || !valid_hex_session(session_id) ||
        !valid_event_time(event_time, unix_s)) return false;

    int written = snprintf(out, capacity,
        "{\"services\":[{\"service_id\":\"posture\",\"properties\":{"
        "\"ts\":%" PRId64 ",\"session_id\":\"%s\",\"posture_class\":%d,"
        "\"bad_duration_s\":%d,\"pitch\":%d,\"roll\":%d,\"motion_var\":%d,"
        "\"battery\":255,\"fw_ver\":\"" FEATURE_FW "\",\"trigger\":%d,\"ts_valid\":1},"
        "\"event_time\":\"%s\"}]}",
        unix_s, session_id, snapshot->posture_class, snapshot->bad_duration_s,
        snapshot->pitch, snapshot->roll, snapshot->motion_var, snapshot->trigger, event_time);
    if (written < 0 || (size_t)written >= capacity || written >= 1024) {
        out[0] = '\0';
        return false;
    }
    return true;
}
