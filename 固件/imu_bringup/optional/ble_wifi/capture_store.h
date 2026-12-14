#pragma once

#include "capture.h"

#define PAGE_SIZE 4096
#define PER_PAGE 72
#define MAGIC 0x31434d4eU

// NM1 on-flash layout. Data is written first, then the 64-byte commit header.
typedef struct {
    uint32_t magic, id, index, count;
    int64_t start_us, wall_ms;
    uint32_t drops, final, rolling_crc;
    uint32_t reserved[4], header_crc;
    capture_sample_t rows[PER_PAGE];
} page_t;
_Static_assert(sizeof(page_t) == PAGE_SIZE, "page layout");

typedef enum { EMPTY, RECORDING, SAVED, PARTIAL, ERASING, FAULT, TORN } capture_state_t;
typedef struct {
    capture_state_t state;
    uint32_t id, committed, rolling_crc, drops;
    int64_t start_us, wall_ms;
} recovery_t;

typedef uint32_t (*page_crc_t)(uint32_t, const uint8_t *, uint32_t);
typedef bool (*page_read_t)(unsigned index, page_t *page);
recovery_t capture_scan(page_t *page, unsigned pages, page_read_t read_page, page_crc_t crc);
