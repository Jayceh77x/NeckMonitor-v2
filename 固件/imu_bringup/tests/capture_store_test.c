#include "capture_store.h"
#include "test_check.h"
#include <stdio.h>
#include <string.h>

static page_t flash[3], scratch;
static int failed_index = -1;

static bool read_page(unsigned index, page_t *dst)
{
    if ((int)index == failed_index) return false;
    *dst = flash[index];
    return true;
}

static uint32_t crc(uint32_t seed, const uint8_t *p, uint32_t size)
{
    uint32_t v = ~seed;
    while (size--) {
        v ^= *p++;
        for (unsigned b = 0; b < 8; ++b) v = (v >> 1) ^ ((v & 1) ? 0xedb88320u : 0);
    }
    return ~v;
}

static recovery_t scan(void) { return capture_scan(&scratch, 3, read_page, crc); }

int main(void)
{
    memset(flash, 0xff, sizeof(flash));
    assert(scan().state == EMPTY);
    page_t page = {.magic = MAGIC, .id = 19, .count = PER_PAGE, .start_us = 1000000};
    page.rolling_crc = crc(0, (const uint8_t *)page.rows, sizeof(page.rows));
    page.header_crc = crc(0, (const uint8_t *)&page, offsetof(page_t, header_crc));
    memcpy(flash[0].rows, page.rows, sizeof(page.rows));
    for (unsigned n = 0; n < offsetof(page_t, rows); ++n) {
        memcpy(flash, &page, n);
        recovery_t r = scan();
        assert(r.state == TORN && !r.committed && r.id == scan().id);
    }
    failed_index = 1;
    assert(scan().state == FAULT);
    failed_index = -1;
    flash[1].rows[0].us = 42;
    assert(scan().state == FAULT);
    flash[0] = page;
    recovery_t r = scan();
    assert(r.state == PARTIAL && r.committed == PER_PAGE && r.id == page.id);
    flash[0].rows[0].us++;
    assert(scan().state == FAULT);
    failed_index = 0;
    assert(scan().state == FAULT);
    failed_index = -1;
    page.final = 1;
    page.header_crc = crc(0, (const uint8_t *)&page, offsetof(page_t, header_crc));
    flash[0] = page;
    assert(scan().state == SAVED && scan().committed == PER_PAGE);
    puts("PASS: torn first header, residual pages, read failure, CRC damage, verified prefix and complete page");
}
