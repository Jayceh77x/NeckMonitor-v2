#include "capture.h"

#include <inttypes.h>
#include <stddef.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/time.h>
#include "esp_log.h"
#include "esp_partition.h"
#include "esp_random.h"
#include "esp_rom_crc.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "protocomm.h"
#include "protocomm_ble.h"
#include "protocomm_security1.h"

#define PAGE_SIZE 4096
#define PER_PAGE 72
#define MAGIC 0x31434d4eU
#define DURATION_US INT64_C(150000000)
#define WINDOW_MS 300000U
#define COUNTDOWN_US 3000000
#define TAG "nm_capture"

// A sector is self-contained. Program the header last to commit this page.
// Reboot only exposes a contiguous prefix of verified, committed pages.
typedef struct {
    uint32_t magic, id, index, count;
    int64_t start_us, wall_ms;
    uint32_t drops, final, rolling_crc;
    uint32_t reserved[4], header_crc;
    capture_sample_t rows[PER_PAGE];
} page_t;
_Static_assert(sizeof(page_t) == PAGE_SIZE, "page layout");
static page_t page;
static const esp_partition_t *part;
static SemaphoreHandle_t lock;
static QueueHandle_t samples;
static enum { EMPTY, RECORDING, SAVED, PARTIAL, ERASING, FAULT } state;
static const char *names[] = {"empty", "recording", "saved", "partial", "erasing", "fault"};
static uint32_t id, committed, next_page, buffered, rolling_crc;
static int64_t start_us, wall_ms;
static atomic_uint drops, last_ready_ms, activity_ms;
static atomic_bool receiving;
static bool open_once;
static char device_name[20];
static protocomm_t *pc;
static protocomm_security1_params_t pop;

static unsigned ms_now(void)
{
    return (unsigned)(esp_timer_get_time() / 1000);
}

static bool ready(void)
{
    unsigned last = atomic_load(&last_ready_ms);
    return last != 0 && ms_now() - last < 500;
}

static uint32_t header_crc(void)
{
    return esp_rom_crc32_le(0, (const uint8_t *)&page, offsetof(page_t, header_crc));
}

static uint32_t data_crc(void)
{
    return esp_rom_crc32_le(rolling_crc, (const uint8_t *)page.rows, page.count * sizeof(page.rows[0]));
}

static void recover(void)
{
    state = EMPTY;
    for (unsigned i = 0; i < part->size / PAGE_SIZE; ++i) {
        if (esp_partition_read(part, i * PAGE_SIZE, &page, sizeof(page)) != ESP_OK) {
            state = FAULT;
            return;
        }
        if (page.magic == UINT32_MAX) {
            if (!i) {
                // Power loss during first page write or erasure.
                for (unsigned j = 0; j < PAGE_SIZE; ++j)
                    if (((uint8_t *)&page)[j] != 0xff) state = FAULT;
            }
            return;
        }
        if (page.magic != MAGIC || page.index != i || page.header_crc != header_crc() ||
            page.count > PER_PAGE || (!page.final && page.count != PER_PAGE) ||
            (i && (page.id != id || page.start_us != start_us)) || page.rolling_crc != data_crc()) {
            state = committed ? PARTIAL : FAULT;
            return;
        }
        id = page.id;
        start_us = page.start_us;
        wall_ms = page.wall_ms;
        atomic_store(&drops, page.drops);
        committed += page.count;
        rolling_crc = page.rolling_crc;
        state = page.final == 1 ? SAVED : PARTIAL;
        if (page.final) return;
    }
}

static void flush_page(unsigned final)
{
    size_t off = next_page * PAGE_SIZE;
    page.magic = MAGIC;
    page.id = id;
    page.index = next_page;
    page.count = buffered;
    page.start_us = start_us;
    page.wall_ms = wall_ms;
    page.drops = atomic_load(&drops);
    page.final = final;
    page.rolling_crc = data_crc();
    page.header_crc = header_crc();
    size_t header = offsetof(page_t, rows);
    if (off + PAGE_SIZE > part->size ||
        (buffered && esp_partition_write(part, off + header, page.rows, buffered * sizeof(page.rows[0])) != ESP_OK) ||
        esp_partition_write(part, off, &page, header) != ESP_OK) {
        state = committed ? PARTIAL : FAULT;
        atomic_store(&receiving, false);
        return;
    }
    rolling_crc = page.rolling_crc;
    committed += buffered;
    buffered = 0;
    ++next_page;
    if (final) {
        atomic_store(&receiving, false);
        state = final == 1 ? SAVED : PARTIAL;
        ESP_LOGI(TAG, "Finished: %s, samples=%u", names[state], (unsigned)committed);
    }
}

void capture_feed(const capture_sample_t *sample)
{
    if (!samples) return;
    if (sample->calibrated && sample->valid) atomic_store(&last_ready_ms, ms_now());
    if (atomic_load(&receiving) && xQueueSend(samples, sample, 0) != pdTRUE)
        atomic_fetch_add(&drops, 1);
}

// Only the low-priority worker writes Flash. The IMU loop never waits for BLE or erases.
static void writer(void *unused)
{
    capture_sample_t s;
    for (;;) {
        bool have = xQueueReceive(samples, &s, pdMS_TO_TICKS(100)) == pdTRUE;
        xSemaphoreTake(lock, portMAX_DELAY);
        if (state == ERASING) {
            xSemaphoreGive(lock);
            // Erase the first page last, retaining an identifiable prefix on interruption.
            bool ok = true;
            for (size_t end = part->size; end; end -= PAGE_SIZE) {
                if (esp_partition_erase_range(part, end - PAGE_SIZE, PAGE_SIZE) != ESP_OK) {
                    ok = false;
                    break;
                }
                vTaskDelay(pdMS_TO_TICKS(5));
            }
            xSemaphoreTake(lock, portMAX_DELAY);
            id = committed = buffered = next_page = rolling_crc = 0;
            start_us = wall_ms = 0;
            atomic_store(&drops, 0);
            state = ok ? EMPTY : FAULT;
        } else if (state == RECORDING) {
            if (have && s.us >= start_us) {
                if (s.us < start_us + DURATION_US) {
                    page.rows[buffered++] = s;
                    if (buffered == PER_PAGE) flush_page(0);
                } else {
                    flush_page(committed + buffered > 0 ? 1 : 2);
                }
            } else if (!have && esp_timer_get_time() > start_us + DURATION_US + 500000) {
                flush_page(2);
            }
        }
        xSemaphoreGive(lock);
    }
}

// Caller holds lock. A new recording can never replace an existing one.
static bool begin(int64_t host_ms)
{
    if (state != EMPTY || !ready()) return false;
    id = esp_random();
    if (!id) id = 1;
    start_us = esp_timer_get_time() + COUNTDOWN_US;
    if (host_ms == 0) {
        struct timeval tv;
        gettimeofday(&tv, NULL);
        if (tv.tv_sec > 1700000000) host_ms = (int64_t)tv.tv_sec * 1000 + tv.tv_usec / 1000;
    }
    wall_ms = host_ms ? host_ms + COUNTDOWN_US / 1000 : 0;
    state = RECORDING;
    atomic_store(&receiving, true);
    atomic_store(&activity_ms, ms_now());
    ESP_LOGI(TAG, "Armed: 3 s countdown, 150 s capture");
    return true;
}

static bool read_rows(uint8_t *dst, uint32_t first, unsigned count)
{
    if (!count || count > 8 || first >= committed || count > committed - first) return false;
    while (count) {
        unsigned within = first % PER_PAGE;
        unsigned n = count < PER_PAGE - within ? count : PER_PAGE - within;
        size_t off = first / PER_PAGE * PAGE_SIZE + offsetof(page_t, rows) + within * sizeof(capture_sample_t);
        size_t bytes = n * sizeof(capture_sample_t);
        if (esp_partition_read(part, off, dst, bytes) != ESP_OK) return false;
        dst += bytes;
        first += n;
        count -= n;
    }
    return true;
}

// Authenticated status reads never start recording, alter Wi-Fi or publish.
static char link_status[384] = "{}";
static size_t link_length = 2;
_Static_assert(sizeof(link_status) <= 8 * sizeof(capture_sample_t), "status must fit BLE reply");

void capture_set_link_status(const char *status, size_t length)
{
    if (!lock || length > sizeof(link_status) || !length || !status) return;
    if (xSemaphoreTake(lock, 0) != pdTRUE) return;
    memcpy(link_status, status, length);
    link_length = length;
    xSemaphoreGive(lock);
}

// Encrypted endpoint, little endian: S, T (link), R+Unix_ms, D+id+first+count, C+id.
static esp_err_t command(uint32_t session, const uint8_t *in, ssize_t len,
                         uint8_t **out, ssize_t *size, void *ctx)
{
    uint8_t *buf = malloc(8 * sizeof(capture_sample_t));
    if (!buf) return ESP_ERR_NO_MEM;
    *out = buf;
    *size = 0;
    atomic_store(&activity_ms, ms_now());
    xSemaphoreTake(lock, portMAX_DELAY);
    uint32_t wanted = 0;
    if (len >= 5) memcpy(&wanted, in + 1, 4);
    if (len == 1 && in[0] == 'T') {
        memcpy(buf, link_status, link_length);
        *size = link_length;
    } else if (len == 9 && in[0] == 'R') {
        int64_t unix_ms;
        memcpy(&unix_ms, in + 1, 8);
        if (unix_ms > INT64_C(1700000000000) && unix_ms < INT64_C(4102444800000)) begin(unix_ms);
    } else if (len == 10 && in[0] == 'D' && wanted == id && (state == SAVED || state == PARTIAL)) {
        uint32_t first;
        memcpy(&first, in + 5, 4);
        if (read_rows(buf, first, in[9])) *size = in[9] * sizeof(capture_sample_t);
    } else if (len == 5 && in[0] == 'C' && wanted == id &&
               (state == SAVED || state == PARTIAL || state == FAULT)) {
        state = ERASING;
    }
    if (!*size) {
        *size = snprintf((char *)buf, 200, "NM1 %s %08" PRIx32 " %" PRIu32 " %08" PRIx32
                         " %" PRId64 " %" PRId64 " %" PRId64 " %d %u",
                         names[state], id, committed + (state == RECORDING ? buffered : 0),
                         rolling_crc, start_us, wall_ms, esp_timer_get_time(), ready(), atomic_load(&drops));
    }
    xSemaphoreGive(lock);
    return ESP_OK;
}

void capture_init(const char *secret, const char *suffix)
{
    part = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, 0x40, "nm_imu");
    if (!part || part->size != 0x40000 || !secret || !secret[0]) {
        ESP_LOGE(TAG, "Capture partition or setup code missing");
        return;
    }
    recover();
    lock = xSemaphoreCreateMutex();
    samples = xQueueCreate(24, sizeof(capture_sample_t));
    if (!lock || !samples || xTaskCreate(writer, "imu_writer", 3072, NULL, 3, NULL) != pdPASS) {
        if (samples) vQueueDelete(samples);
        samples = NULL;
        ESP_LOGE(TAG, "Cannot start writer");
        return;
    }
    pop = (protocomm_security1_params_t){.data = (const uint8_t *)secret, .len = strlen(secret)};
    snprintf(device_name, sizeof(device_name), "NM_REC_%s", suffix);
    open_once = true;
    ESP_LOGI(TAG, "NM1 ready: %s persisted=%u", names[state], (unsigned)committed);
}

static bool close_ble(void)
{
    if (!pc) return true;
    if (protocomm_ble_stop(pc) != ESP_OK) return false;
    protocomm_delete(pc);
    pc = NULL;
    return true;
}

static void open_ble(void)
{
    static protocomm_ble_name_uuid_t endpoints[] = {{"prov-session", 0x9011}, {"nm-rec", 0x9012}};
    protocomm_ble_config_t cfg = {
        .service_uuid = {0xba,0x24,0x11,0xfe,0x38,0xa0,0x71,0xb5,0xa2,0x4e,0x41,0x85,0x10,0x90,0x43,0x4e},
        .nu_lookup_count = 2, .nu_lookup = endpoints,
    };
    snprintf(cfg.device_name, sizeof(cfg.device_name), "%s", device_name);
    pc = protocomm_new();
    if (!pc) return;
    if (protocomm_ble_start(pc, &cfg) != ESP_OK) {
        protocomm_delete(pc);
        pc = NULL;
        ESP_LOGE(TAG, "BLE startup failed");
        return;
    }
    if (protocomm_set_security(pc, "prov-session", &protocomm_security1, &pop) != ESP_OK ||
        protocomm_add_endpoint(pc, "nm-rec", command, NULL) != ESP_OK) {
        close_ble();
        ESP_LOGE(TAG, "Secure endpoint unavailable");
        return;
    }
    atomic_store(&activity_ms, ms_now());
    ESP_LOGI(TAG, "BLE export available");
}

bool capture_recording(void)
{
    return atomic_load(&receiving);
}

bool capture_allow_provision(void)
{
    if (capture_recording() || !close_ble()) return false;
    open_once = true;
    return true;
}

void capture_poll(bool wake, bool record)
{
    if (!samples) return;
    if (wake || record || open_once) {
        open_once = false;
        if (!pc) open_ble();
        atomic_store(&activity_ms, ms_now());
        if (record) {
            xSemaphoreTake(lock, portMAX_DELAY);
            begin(0);
            xSemaphoreGive(lock);
        }
    }
    if (pc && !atomic_load(&receiving) && ms_now() - atomic_load(&activity_ms) >= WINDOW_MS)
        close_ble();
}
