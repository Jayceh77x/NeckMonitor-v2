#include "telemetry.h"
#include "features.h"
#include "iotda.h"
#include "network.h"
#include "network_config.h"
#include "power.h"

#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "driver/usb_serial_jtag.h"
#include "driver/usb_serial_jtag_vfs.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "nvs.h"

static const char *TAG = "telemetry";
static SemaphoreHandle_t window_lock;
static feature_window_t producer_window;
static feature_window_t worker_window;
static nvs_handle_t rate_store;
static bool have_rate_store;

void telemetry_feed(const float acc_g[3], float pitch_deg, float roll_deg,
                    bool angle_valid, int64_t now_us)
{
    if (!window_lock || xSemaphoreTake(window_lock, 0) != pdTRUE) return;
    if (angle_valid) features_add(&producer_window, acc_g, pitch_deg, roll_deg, now_us);
    else features_reset(&producer_window);
    xSemaphoreGive(window_lock);
}

static void telemetry_task(void *arg)
{
    uint8_t random_bytes[6];
    char session_id[13];
    esp_fill_random(random_bytes, sizeof(random_bytes));
    for (unsigned i = 0; i < sizeof(random_bytes); ++i)
        snprintf(session_id + i * 2, 3, "%02x", random_bytes[i]);
    ESP_LOGI(TAG, "BENCH session=%s fw=0.2.0-bench class=3 bad_duration_s=0 battery=255", session_id);
    ESP_LOGW(TAG, "motion_var provisional: sum(XYZ population variances in g^2)*10000; not team-frozen");
    int input_flags = fcntl(STDIN_FILENO, F_GETFL, 0);
    bool serial_ready = input_flags >= 0 && fcntl(STDIN_FILENO, F_SETFL, input_flags | O_NONBLOCK) == 0;
    if (!serial_ready) ESP_LOGW(TAG, "Nonblocking serial input unavailable; manual sync disabled");
    ESP_LOGI(TAG, "Manual sync: type s + Enter; enabled=%d; minimum interval=60s; no automatic reports",
             BENCH_REPORT_ENABLED && serial_ready);
    int64_t last_sync_s = 0;
    have_rate_store = nvs_open("bench", NVS_READWRITE, &rate_store) == ESP_OK;
    if (have_rate_store) nvs_get_i64(rate_store, "last_sync", &last_sync_s);
    else ESP_LOGW(TAG, "NVS rate persistence unavailable; reports disabled");
    bool requested = false, was_ready = false;
    int64_t last_stats_us = 0, last_wait_us = 0, last_enqueue_us = 0;
    int pending_id = -1, query_attempts = 0;
    unsigned query_sequence = 0;
    int64_t next_shadow_us = 0, ack_deadline_us = 0, shadow_deadline_us = 0;
    bool waiting_ack = false;
    char json[1024];
    while (true) {
        char commands[16];
        ssize_t count = serial_ready ? read(STDIN_FILENO, commands, sizeof(commands)) : -1;
        for (ssize_t i = 0; i < count; ++i) {
            if (commands[i] == 'v' || commands[i] == 'V') { power_set_diagnostics(true); continue; }
            if (commands[i] == 'q' || commands[i] == 'Q') { power_set_diagnostics(false); continue; }
            if (commands[i] == 'p' || commands[i] == 'P') { power_print_status(); continue; }
            if (commands[i] != 's' && commands[i] != 'S') continue;
            if (BENCH_REPORT_ENABLED && have_rate_store) {
                requested = true;
                ESP_LOGI(TAG, "SYNC REQUESTED: waiting for fresh window, time, MQTT and rate limit");
            } else ESP_LOGW(TAG, "SYNC rejected: enable BENCH_REPORT_ENABLED=1 locally; NVS must be available");
        }
        int64_t now_us = esp_timer_get_time();
        if (xSemaphoreTake(window_lock, pdMS_TO_TICKS(10)) == pdTRUE) {
            worker_window = producer_window;
            xSemaphoreGive(window_lock);
        } else {
            vTaskDelay(pdMS_TO_TICKS(100));
            continue;
        }
        feature_snapshot_t snapshot;
        bool ready = features_snapshot(&worker_window, &snapshot) &&
                     now_us >= snapshot.last_us && now_us - snapshot.last_us <= 200000;
        if (ready && !was_ready) ESP_LOGI(TAG, "WINDOW READY: 101 samples covering 5 seconds; bench only");
        was_ready = ready;
        if (ready && power_diagnostics_enabled() && now_us - last_stats_us >= 5000000) {
            last_stats_us = now_us;
            ESP_LOGI(TAG, "WINDOW n=%u span_us=%" PRId64 " pitch=%d roll=%d motion_var=%d variance_g2=%.9f",
                     snapshot.samples, snapshot.last_us - snapshot.first_us,
                     snapshot.pitch, snapshot.roll, snapshot.motion_var, snapshot.variance_g2);
        }
        if (waiting_ack && iotda_properties_acked(pending_id)) {
            waiting_ack = false;
            next_shadow_us = power_diagnostics_enabled() ? now_us + 1000000 : 0;
            shadow_deadline_us = now_us + 20000000;
            query_attempts = 0;
            ESP_LOGI(TAG, "REPORT PUBACK CONFIRMED msg_id=%d; shadow_diagnostics=%d; not a backend receipt",
                     pending_id, power_diagnostics_enabled());
        }
        if (waiting_ack && now_us >= ack_deadline_us) {
            waiting_ack = false;
            ESP_LOGW(TAG, "REPORT ACK TIMEOUT msg_id=%d; queued delivery uncertain; no automatic duplicate", pending_id);
        }
        if (next_shadow_us && !power_diagnostics_enabled()) next_shadow_us = 0;
        if (next_shadow_us && now_us >= shadow_deadline_us) {
            next_shadow_us = 0;
            ESP_LOGW(TAG, "SHADOW diagnostic deadline reached; no saved-property claim");
        }
        if (next_shadow_us && now_us >= next_shadow_us && iotda_is_connected()) {
            char request_id[24];
            snprintf(request_id, sizeof(request_id), "%s%04x", session_id, ++query_sequence & 0xffff);
            int id = iotda_request_shadow(request_id);
            if (id >= 0) {
                ++query_attempts;
                ESP_LOGI(TAG, "SHADOW REQUEST request_id=%s msg_id=%d attempt=%d", request_id, id, query_attempts);
                next_shadow_us = query_attempts < 3 ? now_us + 5000000 : 0;
            } else next_shadow_us = now_us + 1000000;
        }
        int64_t unix_s;
        if (requested && !waiting_ack && !next_shadow_us && ready &&
            iotda_is_connected() && network_get_unix_time(&unix_s)) {
            bool rate_ok = (last_sync_s == 0 || unix_s - last_sync_s >= 60) &&
                           (last_enqueue_us == 0 || now_us - last_enqueue_us >= 60000000);
            if (!rate_ok) {
                if (now_us - last_wait_us >= 5000000) {
                    last_wait_us = now_us;
                    ESP_LOGI(TAG, "SYNC waiting: minimum 60-second interval across resets");
                }
            } else {
                time_t now = (time_t)unix_s;
                struct tm utc;
                char event_time[17];
                if (gmtime_r(&now, &utc) && strftime(event_time, sizeof(event_time), "%Y%m%dT%H%M%SZ", &utc) == 16 &&
                    features_bench_json(json, sizeof(json), &snapshot, session_id, unix_s, event_time)) {
                    // Reserve the rate slot before queueing, including across power loss.
                    esp_err_t err = nvs_set_i64(rate_store, "last_sync", unix_s);
                    if (err == ESP_OK) err = nvs_commit(rate_store);
                    if (err != ESP_OK) {
                        ESP_LOGE(TAG, "Rate reservation failed; report not queued: %s", esp_err_to_name(err));
                        requested = false;
                    } else {
                        last_sync_s = unix_s;
                        last_enqueue_us = now_us;
                        ESP_LOGI(TAG, "REPORT_JSON %s", json);
                        pending_id = iotda_enqueue_properties(json, strlen(json));
                        requested = false;
                        if (pending_id >= 0) {
                            waiting_ack = true;
                            ack_deadline_us = now_us + 30000000;
                            ESP_LOGI(TAG, "REPORT QUEUED msg_id=%d bytes=%u", pending_id, (unsigned)strlen(json));
                        } else ESP_LOGW(TAG, "Report not queued; rate slot retained; retry manually after 60s");
                    }
                } else {
                    requested = false;
                    ESP_LOGE(TAG, "Invalid feature payload; report not queued");
                }
            }
        }
        vTaskDelay(pdMS_TO_TICKS(power_is_eco() ? 250 : 100));
    }
}

esp_err_t telemetry_start(void)
{
    if (window_lock) return ESP_ERR_INVALID_STATE;
    // In IDF 6.1 the VFS nonblocking read checks the driver's RX ring buffer.
    // Merely setting O_NONBLOCK on the default polling console receives nothing.
    if (!usb_serial_jtag_is_driver_installed()) {
        usb_serial_jtag_driver_config_t config = {
            .tx_buffer_size = 2048,
            .rx_buffer_size = 256,
        };
        esp_err_t err = usb_serial_jtag_driver_install(&config);
        if (err != ESP_OK) return err;
    }
    usb_serial_jtag_vfs_use_driver();
    window_lock = xSemaphoreCreateMutex();
    if (!window_lock) return ESP_ERR_NO_MEM;
    if (xTaskCreate(telemetry_task, "bench_features", 8192, NULL, 2, NULL) != pdPASS) {
        vSemaphoreDelete(window_lock);
        window_lock = NULL;
        return ESP_ERR_NO_MEM;
    }
    return ESP_OK;
}
