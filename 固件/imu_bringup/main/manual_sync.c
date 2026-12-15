#include "manual_sync.h"

bool manual_sync_step(wear_tracker_t *wear, bool wearing,
                      const feature_snapshot_t *snapshot, int64_t unix_s, int64_t now_us,
                      manual_sync_state_t *state, wear_event_sink_t sink, void *context)
{
    if (!wear || !snapshot || !state || !sink) return false;
    /* A logical degraded timestamp is not wall-clock evidence for the
     * persistent rate slot. Only the monotonic elapsed interval applies. */
    int64_t rate_unix_s = snapshot->ts_valid ? unix_s : 0;
    if (wear_rate_limited(rate_unix_s, state->last_sync_s, now_us,
                          state->last_enqueue_us)) return false;
    int64_t event_s = snapshot->ts_valid ? unix_s : state->last_event_s + 1;
    if (event_s <= 0 || event_s > INT32_MAX) return false;

    wear_event_t manual = {.data = *snapshot, .unix_s = event_s};
    bool saved = wearing ? wear_sync_checked(wear, event_s, &manual, sink, context) :
                           sink(context, &manual, 1);
    if (!saved) return false;
    /* The sink may have advanced event_s after an SNTP rollback. Preserve the
     * actual persisted timestamp, not the rejected wall-clock candidate. */
    state->last_event_s = manual.unix_s;
    state->last_enqueue_us = now_us;
    if (snapshot->ts_valid) state->last_sync_s = unix_s;
    return true;
}