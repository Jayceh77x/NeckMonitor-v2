#include "outbox.h"
#include <stdlib.h>
#include <string.h>

#define SLOT_MAGIC 0x53U
#define SLOT_VERSION 1U
#define SLOT_CRC_OFFSET 25U
#define CP_MAGIC 0x43U
#define CP_VERSION 1U
#define CP_HEADER_BYTES 16U
#define CP_CAPACITY (CP_HEADER_BYTES + OUTBOX_CHECKPOINT_MAX)

_Static_assert(OUTBOX_SLOT_BYTES <= 32, "slot must fit one 32-byte NVS data entry");
_Static_assert(OUTBOX_NVS_BUDGET_BYTES <= 5 * 4096, "NVS budget must retain one free 4 KiB page");

static uint32_t crc32(const void *data, size_t size)
{
    const uint8_t *bytes = data;
    uint32_t hash = UINT32_C(2166136261);
    for (size_t i = 0; i < size; ++i) {
        hash ^= bytes[i];
        hash *= UINT32_C(16777619);
    }
    return hash;
}

static void put16(uint8_t *out, uint16_t value)
{
    out[0] = (uint8_t)value;
    out[1] = (uint8_t)(value >> 8);
}

static uint16_t get16(const uint8_t *in)
{
    return (uint16_t)(in[0] | (uint16_t)in[1] << 8);
}

static void put32(uint8_t *out, uint32_t value)
{
    for (unsigned i = 0; i < 4; ++i) out[i] = (uint8_t)(value >> (i * 8));
}

static uint32_t get32(const uint8_t *in)
{
    uint32_t value = 0;
    for (unsigned i = 0; i < 4; ++i) value |= (uint32_t)in[i] << (i * 8);
    return value;
}

static int hex_nibble(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static bool encode_slot(uint8_t raw[OUTBOX_SLOT_BYTES], const char session[13],
                        const wear_event_t *event, uint32_t sequence)
{
    if (!session || !memchr(session, '\0', 13) || !event ||
        event->unix_s < 0 || event->unix_s > INT32_MAX ||
        event->data.pitch < -18000 || event->data.pitch > 18000 ||
        event->data.roll < -18000 || event->data.roll > 18000 ||
        event->data.motion_var < 0 || event->data.motion_var > 32767 ||
        event->data.posture_class < 0 || event->data.posture_class > 3 ||
        event->data.bad_duration_s < 0 || event->data.bad_duration_s > 60 ||
        event->data.trigger < 0 || event->data.trigger > 4 ||
        event->data.ts_valid < 0 || event->data.ts_valid > 1) return false;
    memset(raw, 0, OUTBOX_SLOT_BYTES);
    raw[0] = SLOT_MAGIC;
    raw[1] = SLOT_VERSION;
    put32(raw + 2, sequence);
    put32(raw + 6, (uint32_t)event->unix_s);
    uint16_t uppercase = 0;
    for (unsigned i = 0; i < 6; ++i) {
        int high = hex_nibble(session[i * 2]);
        int low = hex_nibble(session[i * 2 + 1]);
        if (high < 0 || low < 0) return false;
        raw[10 + i] = (uint8_t)(high << 4 | low);
        if (session[i * 2] >= 'A' && session[i * 2] <= 'F') uppercase |= 1U << (i * 2);
        if (session[i * 2 + 1] >= 'A' && session[i * 2 + 1] <= 'F')
            uppercase |= 1U << (i * 2 + 1);
    }
    put16(raw + 16, (uint16_t)(int16_t)event->data.pitch);
    put16(raw + 18, (uint16_t)(int16_t)event->data.roll);
    put16(raw + 20, (uint16_t)event->data.motion_var);
    raw[22] = (uint8_t)event->data.posture_class;
    raw[23] = (uint8_t)event->data.bad_duration_s;
    raw[24] = (uint8_t)event->data.trigger;
    put16(raw + SLOT_CRC_OFFSET, uppercase | (event->data.ts_valid ? 0x8000U : 0));
    put32(raw + SLOT_CRC_OFFSET + 2, crc32(raw, SLOT_CRC_OFFSET + 2));
    return true;
}

static bool decode_slot(const uint8_t *raw, size_t size, unsigned slot,
                        wear_event_t *event, char session[13], uint32_t *sequence)
{
    static const char hex[] = "0123456789abcdef";
    if (size != OUTBOX_SLOT_BYTES || raw[0] != SLOT_MAGIC || raw[1] != SLOT_VERSION ||
        get32(raw + SLOT_CRC_OFFSET + 2) != crc32(raw, SLOT_CRC_OFFSET + 2)) return false;
    uint32_t serial = get32(raw + 2);
    uint32_t timestamp = get32(raw + 6);
    int pitch = (int16_t)get16(raw + 16);
    int roll = (int16_t)get16(raw + 18);
    unsigned motion = get16(raw + 20);
    if (serial % OUTBOX_CAPACITY != slot || timestamp > INT32_MAX ||
        pitch < -18000 || pitch > 18000 || roll < -18000 || roll > 18000 || motion > 32767 ||
        raw[22] > 3 || raw[23] > 60 || raw[24] > 4 || (get16(raw + 25) & ~0x8fffU)) return false;
    memset(event, 0, sizeof(*event));
    event->unix_s = timestamp;
    event->data.samples = FEATURE_SAMPLES;
    event->data.first_us = 0;
    event->data.last_us = INT64_C(5000000);
    event->data.pitch = pitch;
    event->data.roll = roll;
    event->data.motion_var = (int)motion;
    event->data.posture_class = raw[22];
    event->data.bad_duration_s = raw[23];
    event->data.trigger = raw[24];
    event->data.ts_valid = (get16(raw + 25) & 0x8000U) ? 1 : 0;
    uint16_t uppercase = get16(raw + 25);
    for (unsigned i = 0; i < 6; ++i) {
        uint8_t byte = raw[10 + i];
        unsigned high = byte >> 4, low = byte & 15;
        session[i * 2] = hex[high];
        session[i * 2 + 1] = hex[low];
        if (uppercase & (1U << (i * 2))) session[i * 2] = (char)(session[i * 2] - 'a' + 'A');
        if (uppercase & (1U << (i * 2 + 1)))
            session[i * 2 + 1] = (char)(session[i * 2 + 1] - 'a' + 'A');
    }
    session[12] = '\0';
    *sequence = serial;
    return true;
}

static void slot_key(char key[5], unsigned slot)
{
    key[0] = 'e';
    key[1] = (char)('0' + slot / 100);
    key[2] = (char)('0' + slot / 10 % 10);
    key[3] = (char)('0' + slot % 10);
    key[4] = '\0';
}

void outbox_attach(outbox_t *q, outbox_storage_t storage)
{
    if (q) q->storage = storage;
}

static bool write_slot(outbox_t *q, const pending_t *item)
{
    uint8_t raw[OUTBOX_SLOT_BYTES];
    char key[5];
    if (!encode_slot(raw, item->session, &item->event, item->sequence)) return false;
    slot_key(key, item->slot);
    return q->storage.save(q->storage.context, key, raw, sizeof(raw));
}

static bool erase_slot(outbox_t *q, const pending_t *item)
{
    char key[5];
    if (!q->storage.erase) return false;
    slot_key(key, item->slot);
    return q->storage.erase(q->storage.context, key);
}

static bool save_checkpoint(outbox_t *q, const void *checkpoint, size_t checkpoint_size)
{
    if (!q || checkpoint_size > OUTBOX_CHECKPOINT_MAX || (checkpoint_size && !checkpoint)) return false;
    if (!q->storage.save) return true;
    uint8_t raw[CP_CAPACITY];
    memset(raw, 0, sizeof(raw));
    raw[0] = CP_MAGIC;
    raw[1] = CP_VERSION;
    put32(raw + 2, q->next_sequence);
    put16(raw + 6, (uint16_t)checkpoint_size);
    if (checkpoint_size) memcpy(raw + CP_HEADER_BYTES, checkpoint, checkpoint_size);
    put32(raw + 12, crc32(raw, CP_HEADER_BYTES + checkpoint_size));
    return q->storage.save(q->storage.context, "relay_cp", raw, CP_HEADER_BYTES + checkpoint_size);
}

bool outbox_save(outbox_t *q, const void *checkpoint, size_t checkpoint_size)
{
    return save_checkpoint(q, checkpoint, checkpoint_size);
}

static void rollback_append(outbox_t *q, pending_t *old_back, pending_t *first, unsigned added)
{
    if (old_back) old_back->next = NULL;
    else q->front = NULL;
    q->back = old_back;
    q->backlog -= added;
    while (first) {
        pending_t *next = first->next;
        if (first == &q->reserve) q->reserved = false;
        else free(first);
        first = next;
    }
}

bool outbox_append(outbox_t *q, const char session[13], const wear_event_t events[],
                   unsigned count, bool closing, const void *checkpoint, size_t checkpoint_size)
{
    if (!q || !session || !memchr(session, '\0', 13) || (count && !events) ||
        count > OUTBOX_CAPACITY || q->backlog > OUTBOX_CAPACITY - count ||
        checkpoint_size > OUTBOX_CHECKPOINT_MAX || (checkpoint_size && !checkpoint)) return false;
    if (!count) return outbox_save(q, checkpoint, checkpoint_size);

    pending_t *old_back = q->back;
    pending_t *first = NULL;
    uint32_t old_next = q->next_sequence;
    unsigned added = 0;
    for (; added < count; ++added) {
        pending_t *item = malloc(sizeof(*item));
        if (!item) {
            if (!closing || q->reserved) break;
            item = &q->reserve;
            q->reserved = true;
        }
        memset(item, 0, sizeof(*item));
        item->event = events[added];
        memcpy(item->session, session, sizeof(item->session));
        item->sequence = old_next + added;
        item->slot = item->sequence % OUTBOX_CAPACITY;
        if (q->back) q->back->next = item;
        else q->front = item;
        q->back = item;
        if (!first) first = item;
        ++q->backlog;
    }
    bool stored = added == count;
    if (stored && q->storage.save) {
        for (pending_t *item = first; item; item = item->next) {
            if (!write_slot(q, item)) {
                stored = false;
                break;
            }
        }
    }
    q->next_sequence = stored ? old_next + count : old_next;
    if (stored && q->storage.save && !save_checkpoint(q, checkpoint, checkpoint_size)) stored = false;
    if (stored) {
        if (!q->storage.save) q->next_sequence = old_next + count;
        return true;
    }
    if (q->storage.erase) {
        for (pending_t *item = first; item; item = item->next) (void)erase_slot(q, item);
    }
    q->next_sequence = old_next;
    rollback_append(q, old_back, first, added);
    return false;
}

bool outbox_push(outbox_t *q, const char session[13], wear_event_t event, bool closing)
{
    return outbox_append(q, session, &event, 1, closing, NULL, 0);
}

void outbox_pop(outbox_t *q)
{
    (void)outbox_pop_saved(q, NULL, 0);
}

bool outbox_pop_saved(outbox_t *q, const void *checkpoint, size_t checkpoint_size)
{
    if (!q || !q->front) return false;
    if (q->storage.save) {
        if (!erase_slot(q, q->front) || !save_checkpoint(q, checkpoint, checkpoint_size)) return false;
    }
    pending_t *done = q->front;
    q->front = done->next;
    if (!q->front) q->back = NULL;
    if (done == &q->reserve) q->reserved = false;
    else free(done);
    --q->backlog;
    return true;
}

static void free_restored(pending_t *front)
{
    while (front) {
        pending_t *next = front->next;
        free(front);
        front = next;
    }
}

bool outbox_restore(outbox_t *q, void *checkpoint, size_t checkpoint_capacity,
                    size_t *checkpoint_size)
{
    if (!q || !checkpoint_size || !q->storage.load || q->front || q->back || q->backlog) return false;
    uint8_t cp_raw[CP_CAPACITY];
    size_t cp_size = 0;
    if (!q->storage.load(q->storage.context, "relay_cp", cp_raw, sizeof(cp_raw), &cp_size)) return false;
    if (!cp_size) {
        q->next_sequence = 0;
        *checkpoint_size = 0;
    } else {
        if (cp_size < CP_HEADER_BYTES || cp_raw[0] != CP_MAGIC || cp_raw[1] != CP_VERSION) return false;
        uint16_t payload_size = get16(cp_raw + 6);
        if (payload_size > checkpoint_capacity || cp_size != CP_HEADER_BYTES + payload_size ||
            (payload_size && !checkpoint)) return false;
        uint32_t stored_crc = get32(cp_raw + 12);
        memset(cp_raw + 12, 0, 4);
        if (stored_crc != crc32(cp_raw, cp_size)) return false;
        q->next_sequence = get32(cp_raw + 2);
        if (payload_size) memcpy(checkpoint, cp_raw + CP_HEADER_BYTES, payload_size);
        *checkpoint_size = payload_size;
    }

    pending_t *front = NULL, *back = NULL;
    unsigned count = 0;
    for (unsigned slot = 0; slot < OUTBOX_CAPACITY; ++slot) {
        uint8_t raw[OUTBOX_SLOT_BYTES];
        char key[5];
        size_t size = 0;
        slot_key(key, slot);
        if (!q->storage.load(q->storage.context, key, raw, sizeof(raw), &size)) {
            free_restored(front);
            return false;
        }
        if (!size) continue;
        wear_event_t event;
        char session[13];
        uint32_t sequence;
        if (!decode_slot(raw, size, slot, &event, session, &sequence)) {
            free_restored(front);
            return false;
        }
        uint32_t age = q->next_sequence - sequence;
        /* A slot at/after next_sequence was written before its checkpoint and
         * is deliberately invisible. Ages beyond capacity are stale slots. */
        if (!age || age > OUTBOX_CAPACITY) continue;
        pending_t *item = malloc(sizeof(*item));
        if (!item) {
            free_restored(front);
            return false;
        }
        memset(item, 0, sizeof(*item));
        item->event = event;
        item->event.data.trigger = 4;
        memcpy(item->session, session, sizeof(item->session));
        item->sequence = sequence;
        item->slot = (uint16_t)slot;
        pending_t **link = &front;
        while (*link && q->next_sequence - (*link)->sequence >= age) link = &(*link)->next;
        item->next = *link;
        *link = item;
        if (!item->next) back = item;
        ++count;
    }
    q->front = front;
    q->back = back;
    q->backlog = count;
    q->reserved = false;
    return true;
}

bool outbox_stamp(wear_event_t events[], unsigned count, bool connected, int64_t *last_unix_s)
{
    if (!last_unix_s || *last_unix_s < 0 || *last_unix_s > INT32_MAX || (count && !events)) return false;
    int64_t next = *last_unix_s;
    for (unsigned i = 0; i < count; ++i) {
        if (events[i].unix_s < 0 || events[i].unix_s > INT32_MAX) return false;
        if (events[i].unix_s <= next) {
            if (next == INT32_MAX) return false;
            next++;
        } else {
            next = events[i].unix_s;
        }
    }
    for (unsigned i = 0; i < count; ++i) {
        if (events[i].unix_s <= *last_unix_s) events[i].unix_s = *last_unix_s + 1;
        *last_unix_s = events[i].unix_s;
        if (!connected) events[i].data.trigger = 4;
    }
    return true;
}

void outbox_mark_backlog(outbox_t *q)
{
    if (!q) return;
    for (pending_t *item = q->front; item; item = item->next) item->event.data.trigger = 4;
}

int64_t outbox_latest_timestamp(const outbox_t *q)
{
    int64_t latest = 0;
    if (!q) return 0;
    for (pending_t *item = q->front; item; item = item->next) {
        if (item->event.unix_s > latest) latest = item->event.unix_s;
    }
    return latest;
}

bool outbox_finish(outbox_t *q, const char session[13], closing_t *end, bool connected)
{
    if (!q || q->storage.save) return false;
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
