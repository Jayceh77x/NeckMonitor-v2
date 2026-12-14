#include "outbox.h"
#include <stdlib.h>
#include <string.h>

bool outbox_push(outbox_t *q, const char session[13], wear_event_t event, bool closing)
{
    if (q->backlog >= 200) return false;
    pending_t *item = malloc(sizeof(*item));
    if (!item) {
        if (!closing || q->reserved) return false;
        item = &q->reserve;
        q->reserved = true;
    }
    *item = (pending_t){.event = event};
    memcpy(item->session, session, sizeof(item->session));
    if (q->back) q->back->next = item;
    else q->front = item;
    q->back = item;
    ++q->backlog;
    return true;
}

void outbox_pop(outbox_t *q)
{
    pending_t *done = q->front;
    q->front = done->next;
    if (!q->front) q->back = NULL;
    if (done == &q->reserve) q->reserved = false;
    else free(done);
    --q->backlog;
}

bool outbox_finish(outbox_t *q, const char session[13], closing_t *end, bool connected)
{
    while (end->next < end->count) {
        wear_event_t *event = &end->events[end->next];
        if (!connected) event->data.trigger = 4;
        if (!outbox_push(q, session, *event, true)) {
            for (unsigned i = end->next; i < end->count; ++i) end->events[i].data.trigger = 4;
            return false;
        }
        ++end->next;
    }
    return true;
}
