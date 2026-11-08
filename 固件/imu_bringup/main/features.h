#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define FEATURE_SAMPLES 101

/* Portable bench statistics. Acceleration is in g; time is monotonic us.
 * The motion_var scale is provisional until all three teammates agree. */
typedef struct {
    unsigned samples;
    unsigned next;
    float acc_g[FEATURE_SAMPLES][3];
    float pitch_deg[FEATURE_SAMPLES];
    float roll_deg[FEATURE_SAMPLES];
    int64_t uptime_us[FEATURE_SAMPLES];
} feature_window_t;

typedef struct {
    unsigned samples;
    int64_t first_us;
    int64_t last_us;
    double variance_g2;
    int pitch;
    int roll;
    int motion_var;
} feature_snapshot_t;

void features_reset(feature_window_t *window);

/* A non-finite value, negative/non-increasing time or gap >75 ms clears the
 * window and discards the offending sample. True means the retained 101
 * points cover 4.9..5.1 seconds; snapshot() computes the actual statistics. */
bool features_add(feature_window_t *window, const float acc[3],
                  float pitch_deg, float roll_deg, int64_t now_us);

/* pitch: arithmetic mean; roll: circular mean (undefined means false).
 * motion_var = round(sum(population variances of XYZ in g^2) * 10000),
 * saturated to 0..32767. Angles are degrees *100, limited to +/-18000. */
bool features_snapshot(const feature_window_t *window, feature_snapshot_t *out);

/* Complete bench-only payload, with class=3 (physically not worn), zero new
 * bad seconds, battery=255 and trigger=2. session_id is a 12-hex TEST session,
 * not a detected wearing session. event_time must equal unix_s in UTC.
 * On failure the output is empty when a writable buffer is available. */
bool features_bench_json(char *out, size_t capacity,
                         const feature_snapshot_t *snapshot,
                         const char session_id[13], int64_t unix_s,
                         const char *event_time);
