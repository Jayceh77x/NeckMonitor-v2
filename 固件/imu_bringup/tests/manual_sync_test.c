#include <stdio.h>
#include <string.h>
#include "test_check.h"
#include "manual_sync.h"
#include "outbox.h"

typedef struct {
    outbox_t queue;
    int64_t stamp;
    unsigned calls;
} sink_t;

static bool persist(void *opaque, wear_event_t events[], unsigned count)
{
    sink_t *sink = opaque;
    ++sink->calls;
    if (!outbox_stamp(events, count, true, &sink->stamp)) return false;
    int64_t checkpoint = sink->stamp;
    return outbox_append(&sink->queue, "abcdef012345", events, count, false,
                         &checkpoint, sizeof(checkpoint));
}

static feature_snapshot_t snapshot(int ts_valid)
{
    return (feature_snapshot_t){
        .samples = FEATURE_SAMPLES, .first_us = 0, .last_us = 5000000,
        .pitch = 100, .roll = 100, .motion_var = 1,
        .posture_class = 1, .bad_duration_s = 1, .trigger = 2, .ts_valid = ts_valid,
    };
}

int main(void)
{
    sink_t sink = {0};
    manual_sync_state_t state = {0};
    feature_snapshot_t degraded = snapshot(0);
    wear_tracker_t wear = {0};

    assert(manual_sync_step(&wear, false, &degraded, 1, 1000000, &state, persist, &sink));
    assert(state.last_event_s == 1 && !state.last_sync_s && state.last_enqueue_us == 1000000);
    assert(!manual_sync_step(&wear, false, &degraded, 2, 30000000, &state, persist, &sink));
    assert(sink.calls == 1 && state.last_event_s == 1 && state.last_enqueue_us == 1000000);
    assert(manual_sync_step(&wear, false, &degraded, 2, 61000000, &state, persist, &sink));
    assert(sink.calls == 2 && state.last_event_s == 2);
    assert(sink.queue.back->event.unix_s == 2);

    sink_t valid_sink = {0};
    manual_sync_state_t valid = {0};
    feature_snapshot_t synced = snapshot(1);
    assert(manual_sync_step(&wear, false, &synced, 1000, 1000000, &valid, persist, &valid_sink));
    assert(valid.last_event_s == 1000 && valid.last_sync_s == 1000);
    assert(manual_sync_step(&wear, false, &synced, 800, 61000000, &valid, persist, &valid_sink));
    assert(valid_sink.calls == 2 && valid.last_event_s == 1001);
    assert(valid_sink.queue.back->event.unix_s == 1001);
    puts("PASS: complete manual gate recovers unsynced and SNTP rollback with increasing ts");
    return 0;
}