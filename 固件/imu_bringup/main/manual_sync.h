#pragma once

#include "features.h"

typedef struct {
    int64_t last_sync_s;
    int64_t last_event_s;
    int64_t last_enqueue_us;
} manual_sync_state_t;

/* Complete manual gate: rate limit, logical timestamp selection, event
 * generation and durable sink. State changes only after the sink accepts. */
bool manual_sync_step(wear_tracker_t *wear, bool wearing,
                      const feature_snapshot_t *snapshot, int64_t unix_s, int64_t now_us,
                      manual_sync_state_t *state, wear_event_sink_t sink, void *context);