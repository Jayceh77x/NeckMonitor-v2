#pragma once

#include "features.h"

#define OUTBOX_CAPACITY 200U
#define OUTBOX_CHECKPOINT_MAX 512U
#define OUTBOX_SLOT_BYTES 31U

/* Conservative static budget: each 31-byte slot uses at most three 32-byte
 * NVS entries (metadata + data + spare). Add 18 entries for the checkpoint
 * and 12 for Wi-Fi, rate, namespaces and five active-page headers. The budget
 * deliberately leaves one complete 4 KiB page free for atomic compaction. */
#define OUTBOX_NVS_ENTRY_BYTES 32U
#define OUTBOX_NVS_SLOT_ENTRIES 3U
#define OUTBOX_NVS_CHECKPOINT_ENTRIES 18U
#define OUTBOX_NVS_OTHER_ENTRIES 12U
#define OUTBOX_NVS_BUDGET_BYTES \
    ((OUTBOX_CAPACITY * OUTBOX_NVS_SLOT_ENTRIES + OUTBOX_NVS_CHECKPOINT_ENTRIES + \
      OUTBOX_NVS_OTHER_ENTRIES) * OUTBOX_NVS_ENTRY_BYTES)

typedef struct pending {
    wear_event_t event;
    char session[13];
    struct pending *next;
    uint32_t sequence;
    uint16_t slot;
} pending_t;

typedef bool (*outbox_save_fn)(void *context, const char *key, const void *data, size_t size);
typedef bool (*outbox_load_fn)(void *context, const char *key, void *data,
                               size_t capacity, size_t *size);
typedef bool (*outbox_erase_fn)(void *context, const char *key);

typedef struct {
    void *context;
    outbox_save_fn save;
    outbox_load_fn load;
    outbox_erase_fn erase;
} outbox_storage_t;

typedef struct {
    pending_t *front, *back;
    unsigned backlog;
    // One allocation-free node guarantees progress even on an empty heap.
    pending_t reserve;
    bool reserved;
    outbox_storage_t storage;
    uint32_t next_sequence;
} outbox_t;

// Single producer and consumer, both in telemetry_task.
void outbox_attach(outbox_t *q, outbox_storage_t storage);
bool outbox_push(outbox_t *q, const char session[13], wear_event_t event, bool closing);
bool outbox_append(outbox_t *q, const char session[13], const wear_event_t events[],
                   unsigned count, bool closing, const void *checkpoint, size_t checkpoint_size);
bool outbox_save(outbox_t *q, const void *checkpoint, size_t checkpoint_size);
bool outbox_restore(outbox_t *q, void *checkpoint, size_t checkpoint_capacity,
                    size_t *checkpoint_size);
void outbox_pop(outbox_t *q);
bool outbox_pop_saved(outbox_t *q, const void *checkpoint, size_t checkpoint_size);

/* Allocate strictly increasing logical seconds and mark a batch created while
 * offline as retransmission. No input is modified when validation fails. */
bool outbox_stamp(wear_event_t events[], unsigned count, bool connected, int64_t *last_unix_s);
void outbox_mark_backlog(outbox_t *q);
int64_t outbox_latest_timestamp(const outbox_t *q);

// A close may include a final bad-time delta before the end marker. Retain
// the unsent suffix across task iterations, independently of heap pressure.
typedef struct {
    wear_event_t events[2];
    unsigned next, count;
} closing_t;

bool outbox_finish(outbox_t *q, const char session[13], closing_t *end, bool connected);
