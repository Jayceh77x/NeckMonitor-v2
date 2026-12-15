#pragma once

#include "features.h"

typedef struct pending {
    wear_event_t event;
    char session[13];
    struct pending *next;
} pending_t;

typedef struct {
    pending_t *front, *back;
    unsigned backlog;
    // One allocation-free node guarantees progress even on an empty heap.
    pending_t reserve;
    bool reserved;
} outbox_t;

// Single producer and consumer, both in telemetry_task.
bool outbox_push(outbox_t *q, const char session[13], wear_event_t event, bool closing);
void outbox_pop(outbox_t *q);

// A close may include a final bad-time delta before the end marker. Retain
// the unsent suffix across task iterations, independently of heap pressure.
typedef struct {
    wear_event_t events[2];
    unsigned next, count;
} closing_t;

bool outbox_finish(outbox_t *q, const char session[13], closing_t *end, bool connected);
