#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define FEATURE_SAMPLES 101
#define FEATURE_FW "0.4.3"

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
    int posture_class, bad_duration_s, trigger, ts_valid;
} feature_snapshot_t;

typedef struct {
    feature_snapshot_t data;
    int64_t unix_s;
} wear_event_t;

/* The sink must durably accept the whole batch before true is returned. */
typedef bool (*wear_event_sink_t)(void *context, wear_event_t events[], unsigned count);

typedef struct {
    int neutral_pitch, neutral_roll;
    float neutral_g[3];
    int state, candidate;
    int64_t last_us, candidate_us, remainder_us;
    wear_event_t last_match;
} wear_tracker_t;

// Relative to the placement during gyro calibration. REST requires a full
// quiet window. RETURNING briefly suspends classification during removal.
typedef enum { WEAR_MOVING, WEAR_AWAY, WEAR_RETURNING, WEAR_REST } wear_position_t;
wear_position_t wear_position(const feature_window_t *window, const feature_snapshot_t *s);
// A large tilt corroborated by gravity is ambiguous while handling the device.
// Pause the timer without declaring removal until the rest condition is met.
bool wear_handling(const wear_tracker_t *t, const feature_window_t *window);
void wear_pause(wear_tracker_t *t);
/* Latch a removal candidate for at most 30 seconds. Renewed upright wear
 * evidence cancels it; a zero timestamp means no candidate. */
bool wear_removal_update(int64_t *since_us, bool removing, bool worn_evidence, int64_t now_us);
/* Boot-relative timestamps cannot survive a reset. Invalidate only these two
 * values; Unix event time, posture state and the remainder remain intact. */
bool wear_checkpoint_due(int64_t now_us, int64_t saved_us, int64_t attempted_us);
int64_t wear_checkpoint_end_time(const wear_tracker_t *t, int64_t last_event_s);
void wear_restore_boot_timing(wear_tracker_t *t, int64_t *removal_us);

/* Calibrate from a fresh, stable five-second window taken while looking ahead.
 * The mounting used in the group's recording maps falling roll to forward pitch. */
bool wear_begin(wear_tracker_t *t, const feature_window_t *window,
                const feature_snapshot_t *s, int64_t unix_s, wear_event_t *initial);
/* Return 0..2 timestamped reports: outstanding bad seconds, then the new state.
 * Invoke only with fresh windows. Gaps interrupt dwell and are never timed. */
unsigned wear_step(wear_tracker_t *t, const feature_window_t *window,
                   const feature_snapshot_t *s, int64_t unix_s, wear_event_t events[2]);
unsigned wear_end(wear_tracker_t *t, int64_t unix_s, wear_event_t events[2]);
bool wear_sync(wear_tracker_t *t, int64_t unix_s, wear_event_t *event);

/* Transactional wrappers restore the tracker when the durable sink rejects
 * any event. Existing non-checked APIs remain available for pure algorithms. */
bool wear_begin_checked(wear_tracker_t *t, const feature_window_t *window,
                        const feature_snapshot_t *s, int64_t unix_s, wear_event_t *initial,
                        wear_event_sink_t sink, void *context);
unsigned wear_step_checked(wear_tracker_t *t, const feature_window_t *window,
                           const feature_snapshot_t *s, int64_t unix_s, wear_event_t events[2],
                           wear_event_sink_t sink, void *context);
bool wear_sync_checked(wear_tracker_t *t, int64_t unix_s, wear_event_t *event,
                       wear_event_sink_t sink, void *context);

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

/* The snapshot defaults to a manual, non-worn report outside a wear session.
 * Each event carries a delta, never a cumulative duration. Battery is unmeasured.
 * event_time must equal unix_s in UTC.
 * On failure the output is empty when a writable buffer is available. */
bool features_json(char *out, size_t capacity,
                          const feature_snapshot_t *snapshot,
                          const char session_id[13], int64_t unix_s,
                          const char *event_time);
/* Status-aware variant: ts_valid=0 requires a null event_time and omits it. */
bool features_json_status(char *out, size_t capacity,
                          const feature_snapshot_t *snapshot,
                          const char session_id[13], int64_t unix_s,
                          const char *event_time);
/* Negative Unix differences are rollback, not a persistent 60 s wait. The
 * monotonic boot-local slot still applies independently. */
bool wear_rate_limited(int64_t unix_s, int64_t last_sync_s,
                       int64_t now_us, int64_t last_enqueue_us);
