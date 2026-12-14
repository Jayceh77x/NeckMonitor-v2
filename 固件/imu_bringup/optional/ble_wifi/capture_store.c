#include "capture_store.h"

static bool blank(const page_t *p)
{
    for (size_t j = 0; j < sizeof(*p); ++j)
        if (((const uint8_t *)p)[j] != 0xff) return false;
    return true;
}

recovery_t capture_scan(page_t *p, unsigned pages, page_read_t read_page, page_crc_t crc)
{
    recovery_t r = {.state = FAULT};
    for (unsigned i = 0; i < pages; ++i) {
        // A read error must never enable a destructive fault reset. Any
        // preceding verified pages remain downloadable as a partial record.
        if (!read_page(i, p)) return r;
        bool header_ok = p->magic == MAGIC && p->header_crc ==
                         crc(0, (const uint8_t *)p, offsetof(page_t, header_crc));
        if (!header_ok || (!i && !p->count && p->final == 2)) {
            if (i) return r;
            bool empty = blank(p);
            // Bind an explicit reset to this exact uncommitted first sector.
            uint32_t token = crc(0, (const uint8_t *)p, sizeof(*p));
            for (unsigned j = 1; j < pages; ++j)
                if (!read_page(j, p) || !blank(p)) return r;
            if (empty) return (recovery_t){.state = EMPTY};
            return (recovery_t){.state = TORN, .id = token};
        }
        if (!p->id || p->index != i || p->count > PER_PAGE || p->final > 2 ||
            (!p->final && p->count != PER_PAGE) ||
            (i && (p->id != r.id || p->start_us != r.start_us || p->wall_ms != r.wall_ms)) ||
            p->rolling_crc != crc(r.rolling_crc, (const uint8_t *)p->rows,
                                  p->count * sizeof(p->rows[0]))) return r;
        if (!i && !p->count) return r;
        r.id = p->id;
        r.start_us = p->start_us;
        r.wall_ms = p->wall_ms;
        r.drops = p->drops;
        r.committed += p->count;
        r.rolling_crc = p->rolling_crc;
        r.state = p->final == 1 ? SAVED : PARTIAL;
        if (p->final) return r;
    }
    return r;
}
