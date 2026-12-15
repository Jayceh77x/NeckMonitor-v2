#include "telemetry.h"
#include "features.h"
#include "outbox.h"
#include "iotda.h"
#include "network.h"
#include "network_config.h"
#include "power.h"

#ifdef NM_CAPTURE
#include "ble_wifi.h"
#include "capture.h"
#endif
#include <stdlib.h>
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

// RAM only. Store compact events, never raw samples or pre-rendered JSON.
static outbox_t reports;
static unsigned dropped;

static bool remember(const char *session, wear_event_t event)
{
    if (!iotda_is_connected()) event.data.trigger = 4;
    if (!outbox_push(&reports, session, event, false)) {
        ++dropped;
        ESP_LOGE(TAG, "WEAR DROP queue full or out of memory ts=%" PRId64, event.unix_s);
        return false;
    }
    ESP_LOGI(TAG, "EVENT ts=%" PRId64 " class=%d delta_s=%d pitch=%d roll=%d trigger=%d backlog=%u",
             event.unix_s, event.data.posture_class, event.data.bad_duration_s,
             event.data.pitch, event.data.roll, event.data.trigger, reports.backlog);
    return true;
}

static void new_session(char session_id[13])
{
    uint8_t random_bytes[6];
    esp_fill_random(random_bytes, sizeof(random_bytes));
    for (unsigned i = 0; i < sizeof(random_bytes); ++i)
        snprintf(session_id + i * 2, 3, "%02x", random_bytes[i]);
}

// Keep the original device timestamp until PUBACK. The backend de-duplicates
// by (device_id, ts), including if the previous broker receipt was lost.
static unsigned confirmed;
static int confirmed_id;
static int64_t confirmed_ts;
static int confirmed_class, confirmed_delta;
static char confirmed_session[13];

static void confirm_front(int msg_id)
{
    ++confirmed;
    confirmed_id = msg_id;
    confirmed_ts = reports.front->event.unix_s;
    confirmed_class = reports.front->event.data.posture_class;
    confirmed_delta = reports.front->event.data.bad_duration_s;
    memcpy(confirmed_session, reports.front->session, sizeof(confirmed_session));
    outbox_pop(&reports);
}

#ifdef NM_CAPTURE
static void link_status(const char *phase, bool ready, bool synced, int pitch)
{
    char status[384];
    int n = snprintf(status, sizeof(status),
        "{\"fw\":\"" FEATURE_FW "\",\"wifi\":%d,\"time\":%d,\"mqtt\":%d,"
        "\"ready\":%d,\"phase\":\"%s\",\"pitch\":%d,\"pending\":%u,\"drops\":%u,"
        "\"acked\":%u,\"ts\":%" PRId64 ",\"session_id\":\"%s\","
        "\"class\":%d,\"delta\":%d,\"msg_id\":%d}",
        network_is_connected(), synced, iotda_is_connected(), ready, phase, pitch,
        reports.backlog, dropped, confirmed, confirmed_ts, confirmed_session,
        confirmed_class, confirmed_delta, confirmed_id);
    if (n > 0 && (size_t)n < sizeof(status)) capture_set_link_status(status, n);
}
#endif

static void telemetry_task(void *arg)
{
    char session_id[13];
    new_session(session_id);
    ESP_LOGI(TAG, "IDLE session=%s fw=" FEATURE_FW " battery=255 (unmeasured)", session_id);
    wear_tracker_t wear = {0};
    closing_t closing = {0};
    bool wearing = false, finish = false, manual_shadow = false;
    bool automatic_session = false, inhibit_start = false;
    int64_t arm_us = 0, last_tx_us = 0, next_attempt_us = 0;
    int64_t last_event_s = 0, last_hint_us = 0;
    ESP_LOGW(TAG, "motion_var provisional: sum(XYZ population variances in g^2)*10000; not team-frozen");
    int input_flags = fcntl(STDIN_FILENO, F_GETFL, 0);
    bool serial_ready = input_flags >= 0 && fcntl(STDIN_FILENO, F_SETFL, input_flags | O_NONBLOCK) == 0;
    if (!serial_ready) ESP_LOGW(TAG, "Nonblocking serial input unavailable; manual sync disabled");
    ESP_LOGI(TAG, "Manual sync: type s + Enter; enabled=%d; minimum interval=60s; w=start wear, x=end; timed bad delta=60s",
             BENCH_REPORT_ENABLED && serial_ready);
    int64_t last_sync_s = 0;
    have_rate_store = nvs_open("bench", NVS_READWRITE, &rate_store) == ESP_OK;
    if (have_rate_store) nvs_get_i64(rate_store, "last_sync", &last_sync_s);
    else ESP_LOGW(TAG, "NVS rate persistence unavailable; reports disabled");
#ifdef NM_CAPTURE
    const bool automatic = BENCH_REPORT_ENABLED && IOTDA_CONFIGURED && have_rate_store;
#else
    const bool automatic = false;
#endif
    ESP_LOGI(TAG, "AUTO WEAR enabled=%d; calibrate on desk, wear facing forward, put back to end", automatic);
    bool requested = false, was_ready = false;
    int64_t last_stats_us = 0, last_wait_us = 0, last_enqueue_us = 0;
    int pending_id = -1, query_attempts = 0;
    unsigned query_sequence = 0;
    int64_t next_shadow_us = 0, ack_deadline_us = 0, shadow_deadline_us = 0;
    bool waiting_ack = false;
    char json[1024];
    while (true) {
        int64_t now_us = esp_timer_get_time();
        bool begin = false, stop = false;
#ifdef NM_CAPTURE
        if (ble_wifi_take_wear_toggle()) {
            stop = wearing || arm_us;
            begin = !stop;
        }
#endif
        char commands[16];
        ssize_t count = serial_ready ? read(STDIN_FILENO, commands, sizeof(commands)) : -1;
        for (ssize_t i = 0; i < count; ++i) {
            if (commands[i] == 'v' || commands[i] == 'V') { power_set_diagnostics(true); continue; }
            if (commands[i] == 'q' || commands[i] == 'Q') { power_set_diagnostics(false); continue; }
            if (commands[i] == 'p' || commands[i] == 'P') { power_print_status(); continue; }
            if (commands[i] == 'w' || commands[i] == 'W') { begin = true; continue; }
            if (commands[i] == 'x' || commands[i] == 'X') { stop = true; continue; }
            if (commands[i] != 's' && commands[i] != 'S') continue;
            if (BENCH_REPORT_ENABLED && have_rate_store) {
                requested = true;
                ESP_LOGI(TAG, "SYNC REQUESTED: waiting for fresh window, time, MQTT and rate limit");
            } else ESP_LOGW(TAG, "SYNC rejected: enable BENCH_REPORT_ENABLED=1 locally; NVS must be available");
        }
        if (stop) {
            inhibit_start = true;
            if (arm_us) ESP_LOGI(TAG, "WEAR CANCELLED");
            arm_us = 0;
            finish = wearing;
            requested = false;
        } else if (begin && !wearing && !arm_us) {
            if (BENCH_REPORT_ENABLED && have_rate_store) {
                arm_us = now_us;
                requested = false;
                ESP_LOGI(TAG, "WEAR ARM: look ahead, waiting for stable 5 s window and SNTP");
            } else ESP_LOGW(TAG, "WEAR disabled: reporting not configured or NVS unavailable");
        }
        if (xSemaphoreTake(window_lock, pdMS_TO_TICKS(10)) == pdTRUE) {
            worker_window = producer_window;
            xSemaphoreGive(window_lock);
        } else {
            vTaskDelay(pdMS_TO_TICKS(100));
            continue;
        }
        feature_snapshot_t snapshot;
        now_us = esp_timer_get_time();
        bool ready = features_snapshot(&worker_window, &snapshot) &&
                     now_us >= snapshot.last_us && now_us - snapshot.last_us <= 200000;
        if (ready && !was_ready) ESP_LOGI(TAG, "WINDOW READY: 101 samples covering 5 seconds; auto=%d", automatic);
        was_ready = ready;
        if (ready && power_diagnostics_enabled() && now_us - last_stats_us >= 5000000) {
            last_stats_us = now_us;
            ESP_LOGI(TAG, "WINDOW n=%u span_us=%" PRId64 " pitch=%d roll=%d motion_var=%d variance_g2=%.9f",
                     snapshot.samples, snapshot.last_us - snapshot.first_us,
                     snapshot.pitch, snapshot.roll, snapshot.motion_var, snapshot.variance_g2);
        }
        iotda_result_t delivery = waiting_ack ?
            iotda_delivery(pending_id, now_us >= ack_deadline_us) : IOTDA_PENDING;
        if (delivery == IOTDA_ACKED) {
            confirm_front(pending_id);
            waiting_ack = false;
            next_shadow_us = manual_shadow && power_diagnostics_enabled() ? now_us + 1000000 : 0;
            shadow_deadline_us = now_us + 20000000;
            query_attempts = 0;
            ESP_LOGI(TAG, "REPORT PUBACK CONFIRMED msg_id=%d; shadow_diagnostics=%d; not a backend receipt",
                     pending_id, manual_shadow && power_diagnostics_enabled());
        } else if (delivery == IOTDA_EXPIRED) {
            waiting_ack = false;
            reports.front->event.data.trigger = 4;
            next_attempt_us = now_us + 1000000;
            ESP_LOGW(TAG, "REPORT EXPIRED msg_id=%d; retry same ts=%" PRId64, pending_id, reports.front->event.unix_s);
        } else if (waiting_ack && now_us >= ack_deadline_us) {
            ack_deadline_us = now_us + 5000000;
            ESP_LOGW(TAG, "REPORT ACK PENDING msg_id=%d; waiting for MQTT outbox", pending_id);
        }
        if (next_shadow_us && (reports.front || !power_diagnostics_enabled())) next_shadow_us = 0;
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
        int64_t unix_s = 0;
        bool synced = network_get_unix_time(&unix_s);
        wear_event_t events[2];
        unsigned count_events = 0;
        wear_position_t position = automatic && ready ?
            wear_position(&worker_window, &snapshot) : WEAR_MOVING;
        if (position == WEAR_REST) inhibit_start = false;
        bool pickup = !wearing && !arm_us && !inhibit_start && position == WEAR_AWAY;
        bool putting_down = wearing && automatic_session && ready &&
            (position == WEAR_RETURNING || position == WEAR_REST || wear_handling(&wear, &worker_window));
        if (putting_down && wear.last_us != -1) {
            ESP_LOGI(TAG, "WEAR PAUSE: handling or approaching desk pose");
            wear_pause(&wear);
        }
        if (putting_down && position == WEAR_REST && !finish) {
            finish = true;
            requested = false;
                ESP_LOGI(TAG, "AUTO REST: 5 s stable pitch=%d roll=%d variance_g2=%.9f",
                         snapshot.pitch, snapshot.roll, snapshot.variance_g2);
        }
        if (arm_us || pickup) {
            if (ready && snapshot.first_us >= arm_us && synced && unix_s > last_event_s &&
                wear_begin(&wear, &worker_window, &snapshot, unix_s, &events[0])) {
                new_session(session_id);
                wearing = true;
                automatic_session = pickup;
                arm_us = 0;
                count_events = 1;
                ESP_LOGI(TAG, "WEAR START session=%s fw=" FEATURE_FW " neutral_pitch=%d neutral_roll=%d auto=%d",
                         session_id, wear.neutral_pitch, wear.neutral_roll, automatic_session);
            } else if (now_us - last_hint_us > 5000000) {
                last_hint_us = now_us;
                ESP_LOGI(TAG, "WEAR waiting: window=%d time=%d; keep looking ahead", ready, synced);
            }
        } else if (finish) {
            if (!closing.count && synced && unix_s > wear.last_match.unix_s) {
                closing.count = wear_end(&wear, unix_s, closing.events);
                if (automatic_session && position == WEAR_REST && closing.count) {
                    feature_snapshot_t *last = &closing.events[closing.count - 1].data;
                    // Report the placement measurement on the explicit end record.
                    *last = snapshot;
                    last->posture_class = 3;
                    last->bad_duration_s = 0;
                    last->trigger = 1;
                }
            }
            // Keep the old session and immutable end time until BOTH events
            // are queued. Still service MQTT below so a full FIFO can drain.
            if (closing.count && outbox_finish(&reports, session_id, &closing, iotda_is_connected())) {
                last_event_s = closing.events[closing.count - 1].unix_s;
                ESP_LOGI(TAG, "WEAR END session=%s ts=%" PRId64, session_id, last_event_s);
                closing = (closing_t){0};
                finish = wearing = false;
                new_session(session_id);
            }
        } else if (wearing && ready && synced && !putting_down) {
            count_events = wear_step(&wear, &worker_window, &snapshot, unix_s, events);
            if (power_diagnostics_enabled() && now_us - last_hint_us >= 1000000) {
                last_hint_us = now_us;
                ESP_LOGI(TAG, "WEAR LIVE class=%d candidate=%d pitch=%d roll=%d unreported_ms=%" PRId64,
                         wear.state, wear.candidate, wear.last_match.data.pitch, wear.last_match.data.roll,
                         wear.remainder_us / 1000);
            }
        }
        for (unsigned j = 0; j < count_events; ++j) {
            if (remember(session_id, events[j])) last_event_s = events[j].unix_s;
        }

        // Only explicit user sync reserves an NVS rate slot. Do not write flash
        // every time the posture changes. Never charge the same seconds twice.
        if (requested && !arm_us && !finish && !putting_down && !waiting_ack && !reports.front && ready && synced &&
            iotda_is_connected() && unix_s > last_event_s &&
            (!wearing || wear.candidate == wear.state)) {
            if ((last_sync_s && unix_s - last_sync_s < 60) ||
                (last_enqueue_us && now_us - last_enqueue_us < 60000000)) {
                if (now_us - last_wait_us >= 5000000) {
                    last_wait_us = now_us;
                    ESP_LOGI(TAG, "SYNC waiting: minimum 60-second interval across resets");
                }
            } else {
                esp_err_t err = nvs_set_i64(rate_store, "last_sync", unix_s);
                if (err == ESP_OK) err = nvs_commit(rate_store);
                if (err != ESP_OK) {
                    ESP_LOGE(TAG, "Rate reservation failed: %s", esp_err_to_name(err));
                } else {
                    last_sync_s = last_event_s = unix_s;
                    last_enqueue_us = now_us;
                    wear_event_t manual = {.data = snapshot, .unix_s = unix_s};
                    if (!wearing || wear_sync(&wear, unix_s, &manual)) remember(session_id, manual);
                }
                requested = false;
            }
        }

        if (reports.front && !waiting_ack && !iotda_is_connected()) reports.front->event.data.trigger = 4;
        if (reports.front && !waiting_ack && iotda_is_connected() && synced &&
            now_us >= next_attempt_us && (!last_tx_us || now_us - last_tx_us >= 1000000)) {
            const wear_event_t *event = &reports.front->event;
            time_t when = (time_t)event->unix_s;
            struct tm utc;
            char event_time[17];
            if (gmtime_r(&when, &utc) && strftime(event_time, sizeof(event_time), "%Y%m%dT%H%M%SZ", &utc) == 16 &&
                features_json(json, sizeof(json), &event->data, reports.front->session, event->unix_s, event_time)) {
                pending_id = iotda_enqueue_properties(json, strlen(json));
                if (pending_id >= 0) {
                    ESP_LOGI(TAG, "REPORT_JSON %s", json);
                    ESP_LOGI(TAG, "REPORT QUEUED msg_id=%d bytes=%u", pending_id, (unsigned)strlen(json));
                    last_tx_us = now_us;
                    waiting_ack = true;
                    next_shadow_us = 0;
                    manual_shadow = event->data.trigger == 2;
                    ack_deadline_us = now_us + 30000000;
                    // Retain the queue head while ESP-MQTT owns QoS1 retry.
                } else {
                    reports.front->event.data.trigger = 4;
                    next_attempt_us = now_us + 5000000;
                    ESP_LOGW(TAG, "Report not queued; retry in 5 s");
                }
            } else {
                ESP_LOGE(TAG, "Invalid feature payload; report not queued");
                outbox_pop(&reports);
            }
        }
#ifdef NM_CAPTURE
        link_status((finish || putting_down) ? "ending" : (arm_us || pickup) ? "reference" : wearing ? "wearing" : "idle",
                    ready, synced, wearing && ready ? wear.last_match.data.pitch : 0);
#endif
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
    if (xTaskCreate(telemetry_task, "wear_features", 8192, NULL, 2, NULL) != pdPASS) {
        vSemaphoreDelete(window_lock);
        window_lock = NULL;
        return ESP_ERR_NO_MEM;
    }
    return ESP_OK;
}
