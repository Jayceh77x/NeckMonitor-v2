#include "outbox.h"
#include "test_check.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// Host-only allocation fault injection, exercising the production FIFO.
static bool oom;
static void *test_malloc(size_t size) { return oom ? NULL : malloc(size); }
#define malloc test_malloc
#include "../main/outbox.c"
#undef malloc

static void exercise(unsigned queued, bool fail, bool with_delta)
{
    const char session[] = "abcdef012345";
    outbox_t q = {0};
    oom = false;
    for (unsigned i = 0; i < queued; ++i)
        assert(outbox_push(&q, session, (wear_event_t){.unix_s = i + 1}, false));
    oom = fail;
    closing_t end = {.count = with_delta ? 2 : 1};
    if (with_delta)
        end.events[0] = (wear_event_t){.unix_s = 300, .data = {.posture_class = 1, .bad_duration_s = 5}};
    end.events[end.count-1] = (wear_event_t){.unix_s = 305, .data = {.posture_class = 3, .trigger = 1}};
    bool done = outbox_finish(&q, session, &end, false);
    if (queued + end.count > 200) assert(!done);
    unsigned seen = 0;
    while (q.front) {
        assert(q.backlog <= 200 && !strcmp(q.front->session, session));
        wear_event_t event = q.front->event;
        if (seen < queued) assert(event.unix_s == seen + 1);
        else {
            assert(event.data.trigger == 4);
            if (with_delta && seen == queued)
                assert(event.unix_s == 300 && event.data.bad_duration_s == 5);
            else assert(event.unix_s == 305 && event.data.posture_class == 3);
        }
        // Two retries before the simulated PUBACK cannot duplicate a suffix.
        for (int i = 0; i < 2; ++i) outbox_finish(&q, session, &end, true);
        outbox_pop(&q);
        ++seen;
        done = outbox_finish(&q, session, &end, true);
    }
    assert(done && seen == queued + end.count && !q.back && !q.reserved && !q.backlog);
}

typedef struct {
    unsigned char slots[200][32];
    size_t slot_sizes[200];
    unsigned char checkpoint[OUTBOX_CHECKPOINT_MAX + 64];
    size_t checkpoint_size;
    size_t size, max_write, slot_writes, writes;
    bool fail, block_erase;
    const char *fail_key;
} fake_store_t;

static int fake_slot(const char *key)
{
    if (!key || strlen(key) != 4 || key[0] != 'e') return -1;
    for (unsigned i = 1; i < 4; ++i) if (key[i] < '0' || key[i] > '9') return -1;
    int index = (key[1] - '0') * 100 + (key[2] - '0') * 10 + key[3] - '0';
    return index < 200 ? index : -1;
}

static bool fake_save(void *context, const char *key, const void *data, size_t size)
{
    fake_store_t *store = context;
    if (store->fail || (store->fail_key && !strcmp(store->fail_key, key))) return false;
    ++store->writes;
    store->size = size;
    if (size > store->max_write) store->max_write = size;
    int index = fake_slot(key);
    if (index >= 0) {
        if (size > sizeof(store->slots[index])) return false;
        memcpy(store->slots[index], data, size);
        store->slot_sizes[index] = size;
        ++store->slot_writes;
        return true;
    }
    if (strcmp(key, "relay_cp") || size > sizeof(store->checkpoint)) return false;
    memcpy(store->checkpoint, data, size);
    store->checkpoint_size = size;
    return true;
}

static bool fake_load(void *context, const char *key, void *data, size_t capacity, size_t *size)
{
    fake_store_t *store = context;
    if (store->fail) return false;
    int index = fake_slot(key);
    size_t stored_size = index >= 0 ? store->slot_sizes[index] : store->checkpoint_size;
    if (stored_size > capacity) return false;
    if (index >= 0) memcpy(data, store->slots[index], stored_size);
    else if (!strcmp(key, "relay_cp")) memcpy(data, store->checkpoint, stored_size);
    else return false;
    *size = stored_size;
    return true;
}

static bool fake_erase(void *context, const char *key)
{
    fake_store_t *store = context;
    int index = fake_slot(key);
    if (store->fail || store->block_erase || index < 0) return false;
    store->slot_sizes[index] = 0;
    return true;
}

typedef struct {
    int64_t remainder_us;
    int state;
    bool closing;
    char session[13];
} checkpoint_t;

static void persistent_restart(void)
{
    const char session[13] = "abcdef012345";
    fake_store_t store = {0};
    outbox_storage_t storage = {&store, fake_save, fake_load, fake_erase};
    outbox_t queue = {0};
    outbox_attach(&queue, storage);
    wear_event_t events[3] = {
        {.unix_s = 100, .data = {.posture_class = 0, .trigger = 1}},
        {.unix_s = 99, .data = {.posture_class = 1, .bad_duration_s = 25, .trigger = 1}},
        {.unix_s = 100, .data = {.posture_class = 3, .trigger = 1}},
    };
    int64_t last = 99;
    assert(outbox_stamp(events, 3, false, &last) && last == 102);
    for (unsigned i = 0; i < 3; ++i) assert(events[i].data.trigger == 4);
    checkpoint_t checkpoint = {
        .remainder_us = 25000000,
        .state = 1,
        .closing = true,
        .session = "abcdef012345",
    };
    assert(outbox_append(&queue, session, events, 3, true, &checkpoint, sizeof(checkpoint)));
    assert(queue.backlog == 3 && store.size);

    outbox_t restored = {0};
    outbox_attach(&restored, storage);
    checkpoint_t recovered = {0};
    size_t checkpoint_size = sizeof(recovered);
    assert(outbox_restore(&restored, &recovered, sizeof(recovered), &checkpoint_size));
    assert(checkpoint_size == sizeof(recovered));
    assert(recovered.remainder_us == 25000000 && recovered.state == 1 && recovered.closing);
    assert(!strcmp(recovered.session, session) && restored.backlog == 3);
    assert(outbox_latest_timestamp(&restored) == 102);
    for (unsigned i = 0; i < 3; ++i) {
        assert(restored.front && restored.front->event.unix_s == 100 + (int64_t)i);
        assert(restored.front->event.data.trigger == 4);
        assert(!strcmp(restored.front->session, session));
        assert(outbox_pop_saved(&restored, &recovered, sizeof(recovered)));
    }
    assert(!restored.front && !restored.backlog);

    outbox_t restarted_empty = {0};
    outbox_attach(&restarted_empty, storage);
    recovered = (checkpoint_t){0};
    checkpoint_size = sizeof(recovered);
    assert(outbox_restore(&restarted_empty, &recovered, sizeof(recovered), &checkpoint_size));
    assert(!restarted_empty.backlog && checkpoint_size == sizeof(recovered));
    assert(recovered.remainder_us == 25000000 && recovered.closing);

    wear_event_t rejected = {.unix_s = 103, .data = {.posture_class = 1, .bad_duration_s = 1}};
    store.fail = true;
    assert(!outbox_append(&restarted_empty, session, &rejected, 1, false,
                          &recovered, sizeof(recovered)));
    assert(!restarted_empty.backlog);
    store.fail = false;
    assert(outbox_append(&restarted_empty, session, &rejected, 1, false,
                         &recovered, sizeof(recovered)));
    puts("PASS: persistent events, 25 s remainder, closing checkpoint, ACK pop and restart restore");
}

static void slot_power_and_capacity(void)
{
    const char session[13] = "abcdef012345";
    fake_store_t store = {0};
    outbox_storage_t storage = {&store, fake_save, fake_load, fake_erase};
    checkpoint_t checkpoint = {.remainder_us = 25000000, .state = 1, .closing = true,
                               .session = "abcdef012345"};
    wear_event_t event = {.unix_s = 100, .data = {.posture_class = 1, .bad_duration_s = 25,
                                                   .pitch = 2000, .roll = -100, .motion_var = 9,
                                                   .trigger = 4, .ts_valid = 1}};
    outbox_t queue = {0};
    outbox_attach(&queue, storage);

    /* Event slot lands, then the checkpoint fails and cleanup is blocked to
     * emulate a power cut between the two commits. */
    store.fail_key = "relay_cp";
    store.block_erase = true;
    assert(!outbox_append(&queue, session, &event, 1, false, &checkpoint, sizeof(checkpoint)));
    assert(store.slot_sizes[0] == OUTBOX_SLOT_BYTES);
    outbox_t after_event = {0};
    outbox_attach(&after_event, storage);
    checkpoint_t recovered = {0};
    size_t checkpoint_size = sizeof(recovered);
    assert(outbox_restore(&after_event, &recovered, sizeof(recovered), &checkpoint_size));
    assert(!after_event.backlog && !checkpoint_size);

    /* Retrying the same sequence commits the slot and checkpoint. */
    store.fail_key = NULL;
    store.block_erase = false;
    assert(outbox_append(&after_event, session, &event, 1, false,
                         &checkpoint, sizeof(checkpoint)));
    assert(after_event.backlog == 1 && store.slot_writes == 2);
    assert(store.max_write <= OUTBOX_CHECKPOINT_MAX + 64);
    outbox_t after_checkpoint = {0};
    outbox_attach(&after_checkpoint, storage);
    checkpoint_size = sizeof(recovered);
    assert(outbox_restore(&after_checkpoint, &recovered, sizeof(recovered), &checkpoint_size));
    assert(after_checkpoint.backlog == 1 && recovered.remainder_us == 25000000);
    assert(after_checkpoint.front->event.unix_s == 100);
    assert(after_checkpoint.front->event.data.pitch == 2000);
    assert(after_checkpoint.front->event.data.motion_var == 9);
    assert(after_checkpoint.front->event.data.ts_valid == 1);

    /* ACK erases only the head slot. A cut before the repeated checkpoint is
     * safe because the event is already acknowledged and cannot be revived. */
    store.fail_key = "relay_cp";
    assert(!outbox_pop_saved(&after_checkpoint, &recovered, sizeof(recovered)));
    assert(!store.slot_sizes[0] && after_checkpoint.backlog == 1);
    outbox_t after_ack = {0};
    outbox_attach(&after_ack, storage);
    checkpoint_size = sizeof(recovered);
    assert(outbox_restore(&after_ack, &recovered, sizeof(recovered), &checkpoint_size));
    assert(!after_ack.backlog && recovered.closing);

    fake_store_t full_store = {0};
    outbox_storage_t full_storage = {&full_store, fake_save, fake_load, fake_erase};
    outbox_t full = {0};
    outbox_attach(&full, full_storage);
    for (unsigned i = 0; i < 200; ++i) {
        wear_event_t item = {.unix_s = i + 1,
                             .data = {.posture_class = 1, .bad_duration_s = 1,
                                      .pitch = 100, .roll = 100, .motion_var = 1, .trigger = 4}};
        assert(outbox_append(&full, session, &item, 1, false, &checkpoint, sizeof(checkpoint)));
        assert(full.backlog == i + 1);
    }
    assert(full_store.slot_writes == 200);
    assert(full_store.max_write <= OUTBOX_CHECKPOINT_MAX + 64);
    size_t writes = full_store.writes;
    assert(!outbox_append(&full, session, &event, 1, false, &checkpoint, sizeof(checkpoint)));
    assert(full_store.writes == writes && full.backlog == 200);
    outbox_t full_restored = {0};
    outbox_attach(&full_restored, full_storage);
    checkpoint_size = sizeof(recovered);
    assert(outbox_restore(&full_restored, &recovered, sizeof(recovered), &checkpoint_size));
    assert(full_restored.backlog == 200);
    unsigned seen = 0;
    for (pending_t *item = full_restored.front; item; item = item->next) {
        assert(item->event.unix_s == ++seen);
    }
    assert(seen == 200);
    assert(OUTBOX_SLOT_BYTES <= 32);
    assert(OUTBOX_NVS_BUDGET_BYTES <= 5 * 4096);
    puts("PASS: slot/checkpoint/ACK power cuts, slot-scale writes, 200 full and static NVS budget");
}

static void backlog_metadata(void)
{
    const char session[13] = "abcdef012345";
    outbox_t queue = {0};
    wear_event_t events[2] = {
        {.unix_s = 200, .data = {.posture_class = 1, .trigger = 1}},
        {.unix_s = 80, .data = {.posture_class = 3, .trigger = 1}},
    };
    int64_t last = 200;
    assert(outbox_stamp(events, 2, true, &last));
    assert(events[0].unix_s == 201 && events[1].unix_s == 202 && last == 202);
    for (unsigned i = 0; i < 2; ++i) assert(outbox_push(&queue, session, events[i], false));
    outbox_mark_backlog(&queue);
    assert(queue.front->event.data.trigger == 4 && queue.front->next->event.data.trigger == 4);
    events[0].unix_s = 1;
    last = INT32_MAX;
    assert(!outbox_stamp(events, 2, true, &last));
    puts("PASS: every backlog entry is retransmit and timestamps stay strictly increasing");
}

static void power_loss_during_bend(void)
{
    const char session[] = "abcdef012345";
    const int64_t start = 1797178109;
    fake_store_t store = {0};
    outbox_storage_t storage = {&store, fake_save, fake_load, fake_erase};
    outbox_t queue = {0};
    outbox_attach(&queue, storage);
    wear_tracker_t wear = {
        .neutral_roll = 2000, .state = 1, .candidate = 1, .last_us = 0,
        .last_match = {.unix_s = start, .data = {.posture_class = 1}},
    };
    wear_event_t initial = {.unix_s = start};
    assert(outbox_append(&queue, session, &initial, 1, false, &wear, sizeof(wear)));
    feature_window_t window = {.samples = FEATURE_SAMPLES};
    feature_snapshot_t snapshot = {.samples = FEATURE_SAMPLES};
    wear_event_t events[2];
    int64_t saved_us = 0, attempt_us = 0;
    for (int tick = 1; tick <= 900; ++tick) {
        int64_t now_us = tick * INT64_C(50000);
        snapshot.last_us = now_us;
        assert(wear_step(&wear, &window, &snapshot, start + tick / 20, events) == 0);
        if (!wear_checkpoint_due(now_us, saved_us, attempt_us)) continue;
        attempt_us = now_us;
        store.fail_key = tick == 600 ? "relay_cp" : NULL;
        if (outbox_save(&queue, &wear, sizeof(wear))) saved_us = now_us;
    }
    assert(wear.remainder_us == 45000000);
    assert(saved_us == 31000000);
    assert(store.slot_writes == 1 && queue.backlog == 1);

    outbox_attach(&queue, (outbox_storage_t){0});
    while (queue.front) outbox_pop(&queue);
    outbox_t rebooted = {0};
    outbox_attach(&rebooted, storage);
    size_t size = sizeof(wear);
    assert(outbox_restore(&rebooted, &wear, sizeof(wear), &size));
    assert(size == sizeof(wear) && rebooted.backlog == 1);
    assert(wear.remainder_us == 31000000);
    int64_t end_s = wear_checkpoint_end_time(&wear, start);
    assert(end_s == start + 31);
    wear_restore_boot_timing(&wear, NULL);
    assert(wear_end(&wear, end_s, events) == 2);
    assert(events[0].data.bad_duration_s == 31 && events[1].data.posture_class == 3);
    assert(events[1].unix_s == end_s);
    int64_t last = start;
    assert(outbox_stamp(events, 2, false, &last));
    assert(events[1].unix_s == end_s + 1);
    assert(outbox_append(&rebooted, session, events, 2, true, &wear, sizeof(wear)));

    outbox_attach(&rebooted, (outbox_storage_t){0});
    while (rebooted.front) outbox_pop(&rebooted);
    outbox_attach(&rebooted, storage);
    assert(outbox_restore(&rebooted, &wear, sizeof(wear), &size));
    assert(rebooted.backlog == 3 && wear_end(&wear, end_s, events) == 0);
    while (rebooted.front) outbox_pop(&rebooted);
    puts("PASS: 45-second bend, failed checkpoint and bounded retry, close from saved time once");
}

int main(void)
{
    power_loss_during_bend();
    persistent_restart();
    slot_power_and_capacity();
    backlog_metadata();
    for (unsigned i = 0; i < 4; ++i) {
        exercise(0, i & 1, i & 2);
        exercise(199, i & 1, i & 2);
        exercise(200, i & 1, i & 2);
    }
    puts("PASS: disconnection, 0/199/200 queued, allocation failure, ordered delta and exactly one end");
}
