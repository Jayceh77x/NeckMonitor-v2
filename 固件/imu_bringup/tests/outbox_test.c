#include "outbox.h"
#include <assert.h>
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

int main(void)
{
    for (unsigned i = 0; i < 4; ++i) {
        exercise(0, i & 1, i & 2);
        exercise(199, i & 1, i & 2);
        exercise(200, i & 1, i & 2);
    }
    puts("PASS: disconnection, 0/199/200 queued, allocation failure, ordered delta and exactly one end");
}
