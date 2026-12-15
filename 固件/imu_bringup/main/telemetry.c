#include "telemetry.h"
#include "features.h"
#include "manual_sync.h"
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

// Store compact events and their business checkpoint together in NVS. Raw
// samples and pre-rendered JSON never enter the persistent image.
static outbox_t reports;
static unsigned dropped;

#define CHECKPOINT_MAGIC UINT32_C(0x4e4d4351)
#define CHECKPOINT_VERSION UINT32_C(1)

typedef struct {
    uint32_t magic, version;
    char session[13];
    wear_tracker_t wear;
    closing_t closing;
    bool wearing, finish, automatic_session, inhibit_start;
    int64_t last_event_s, removal_us;
} relay_checkpoint_t;

_Static_assert(sizeof(relay_checkpoint_t) <= OUTBOX_CHECKPOINT_MAX, "checkpoint exceeds storage budget");

typedef struct {
    const char *session;
    wear_tracker_t *wear;
    closing_t *closing;
    bool *wearing, *finish, *automatic_session, *inhibit_start;
    int64_t *last_event_s, *removal_us;
} relay_context_t;

static relay_checkpoint_t make_checkpoint(const relay_context_t *relay, int64_t last_event_s)
{
    relay_checkpoint_t checkpoint = {
        .magic = CHECKPOINT_MAGIC,
        .version = CHECKPOINT_VERSION,
        .wear = *relay->wear,
        .closing = *relay->closing,
        .wearing = *relay->wearing,
        .finish = *relay->finish,
        .automatic_session = *relay->automatic_session,
        .inhibit_start = *relay->inhibit_start,
        .last_event_s = last_event_s,
        .removal_us = *relay->removal_us,
    };
    memcpy(checkpoint.session, relay->session, sizeof(checkpoint.session));
    return checkpoint;
}

static bool save_checkpoint(relay_context_t *relay)
{
    relay_checkpoint_t checkpoint = make_checkpoint(relay, *relay->last_event_s);
    return outbox_save(&reports, &checkpoint, sizeof(checkpoint));
}

static bool remember_batch(void *context, wear_event_t events[], unsigned count)
{
    relay_context_t *relay = context;
    int64_t last = *relay->last_event_s;
    if (!outbox_stamp(events, count, iotda_is_connected(), &last)) return false;
    relay_checkpoint_t checkpoint = make_checkpoint(relay, last);
    if (!outbox_append(&reports, relay->session, events, count, *relay->finish,
                       &checkpoint, sizeof(checkpoint))) {
        ESP_LOGE(TAG, "WEAR RETRY: persistent queue rejected %u event(s); state retained", count);
        return false;
    }
    *relay->last_event_s = last;
    for (unsigned i = 0; i < count; ++i) {
        ESP_LOGI(TAG, "EVENT ts=%" PRId64 " class=%d delta_s=%d pitch=%d roll=%d trigger=%d backlog=%u",
                 events[i].unix_s, events[i].data.posture_class, events[i].data.bad_duration_s,
                 events[i].data.pitch, events[i].data.roll, events[i].data.trigger, reports.backlog);
    }
    return true;
}

static bool save_outbox(void *context, const char *key, const void *data, size_t size)
{
    (void)context;
    if (!have_rate_store || nvs_set_blob(rate_store, key, data, size) != ESP_OK) return false;
    return nvs_commit(rate_store) == ESP_OK;
}

static bool load_outbox(void *context, const char *key, void *data, size_t capacity, size_t *size)
{
    (void)context;
    if (!have_rate_store) return false;
    esp_err_t err = nvs_get_blob(rate_store, key, NULL, size);
    if (err == ESP_ERR_NVS_NOT_FOUND) {
        *size = 0;
        return true;
    }
    if (err != ESP_OK || *size > capacity) return false;
    return nvs_get_blob(rate_store, key, data, size) == ESP_OK;
}

static bool erase_outbox(void *context, const char *key)
{
    (void)context;
    if (!have_rate_store) return false;
    esp_err_t err = nvs_erase_key(rate_store, key);
    if (err == ESP_ERR_NVS_NOT_FOUND) err = ESP_OK;
    if (err == ESP_OK) err = nvs_commit(rate_store);
    return err == ESP_OK;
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

static bool confirm_front(int msg_id, relay_context_t *relay)
{
    if (!reports.front) return false;
    int64_t ts = reports.front->event.unix_s;
    int class_id = reports.front->event.data.posture_class;
    int delta = reports.front->event.data.bad_duration_s;
    char session[13];
    memcpy(session, reports.front->session, sizeof(session));
    relay_checkpoint_t checkpoint = make_checkpoint(relay, *relay->last_event_s);
    if (!outbox_pop_saved(&reports, &checkpoint, sizeof(checkpoint))) return false;
    ++confirmed;
    confirmed_id = msg_id;
    confirmed_ts = ts;
    confirmed_class = class_id;
    confirmed_delta = delta;
    memcpy(confirmed_session, session, sizeof(confirmed_session));
    return true;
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
    int64_t last_event_s = 0, last_hint_us = 0, removal_us = 0;
    relay_context_t relay = {
        .session = session_id,
        .wear = &wear,
        .closing = &closing,
        .wearing = &wearing,
        .finish = &finish,
        .automatic_session = &automatic_session,
        .inhibit_start = &inhibit_start,
        .last_event_s = &last_event_s,
        .removal_us = &removal_us,
    };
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
    if (have_rate_store) {
        // Reclaim the experimental whole-image blob from the isolated host
        // iteration. The production HEAD had no such key or persisted events.
        esp_err_t legacy = nvs_erase_key(rate_store, "outbox_v1");
        if (legacy == ESP_OK) legacy = nvs_commit(rate_store);
        if (legacy != ESP_OK && legacy != ESP_ERR_NVS_NOT_FOUND) {
            have_rate_store = false;
            ESP_LOGE(TAG, "Cannot reclaim legacy outbox storage: %s", esp_err_to_name(legacy));
        }
    }
    int64_t restored_end_s = 0;
    if (have_rate_store) {
        outbox_attach(&reports, (outbox_storage_t){NULL, save_outbox, load_outbox, erase_outbox});
        relay_checkpoint_t saved;
        size_t saved_size = sizeof(saved);
        bool valid = outbox_restore(&reports, &saved, sizeof(saved), &saved_size);
        if (valid && saved_size == sizeof(saved)) {
            valid = saved.magic == CHECKPOINT_MAGIC && saved.version == CHECKPOINT_VERSION &&
                    saved.session[12] == '\0' && saved.wear.state >= 0 && saved.wear.state <= 3 &&
                    saved.closing.count <= 2 && saved.closing.next <= saved.closing.count &&
                    (!saved.finish || saved.wearing);
        } else if (valid && saved_size) {
            valid = false;
        }
        if (valid && saved_size) {
            memcpy(session_id, saved.session, sizeof(session_id));
            wear = saved.wear;
            closing = saved.closing;
            wearing = saved.wearing;
            finish = saved.finish;
            automatic_session = saved.automatic_session;
            inhibit_start = saved.inhibit_start;
            last_event_s = saved.last_event_s;
            wear_restore_boot_timing(&wear, &removal_us);
            if (outbox_latest_timestamp(&reports) > last_event_s)
                last_event_s = outbox_latest_timestamp(&reports);
            if (wearing) {
                restored_end_s = wear_checkpoint_end_time(&wear, last_event_s);
                finish = true;
            }
            ESP_LOGI(TAG, "OUTBOX RESTORED pending=%u wearing=%d finish=%d remainder_ms=%" PRId64,
                     reports.backlog, wearing, finish, wear.remainder_us / 1000);
        } else if (!valid) {
            have_rate_store = false;
            outbox_attach(&reports, (outbox_storage_t){0});
            ESP_LOGE(TAG, "Persistent outbox invalid; reporting disabled instead of mixing sessions");
        }
    }
#ifdef NM_CAPTURE
    const bool automatic = BENCH_REPORT_ENABLED && IOTDA_CONFIGURED && have_rate_store;
#else
    const bool automatic = false;
#endif
    ESP_LOGI(TAG, "AUTO WEAR enabled=%d; calibrate on desk, wear facing forward, put back to end", automatic);
    bool requested = false, was_ready = false;
    int64_t last_stats_us = 0, last_wait_us = 0, last_enqueue_us = 0;
    int64_t checkpoint_us = 0, checkpoint_attempt_us = 0;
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
        bool window_valid = features_snapshot(&worker_window, &snapshot) && now_us >= snapshot.last_us;
        bool fresh = window_valid && now_us - snapshot.last_us <= 200000;
        /* Starting or manually syncing still requires a fresh window. During
         * an active session, scheduler delay is not an IMU sampling gap. */
        bool ready = window_valid &&
                     (fresh || (wearing && snapshot.last_us > wear.last_us));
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
            if (confirm_front(pending_id, &relay)) {
                waiting_ack = false;
                next_shadow_us = manual_shadow && power_diagnostics_enabled() ? now_us + 1000000 : 0;
                shadow_deadline_us = now_us + 20000000;
                query_attempts = 0;
                ESP_LOGI(TAG, "REPORT PUBACK CONFIRMED msg_id=%d; shadow_diagnostics=%d; not a backend receipt",
                         pending_id, manual_shadow && power_diagnostics_enabled());
            } else {
                waiting_ack = false;
                outbox_mark_backlog(&reports);
                next_attempt_us = now_us + 1000000;
                ESP_LOGE(TAG, "PUBACK received but persistent dequeue failed; retry same event");
            }
        } else if (delivery == IOTDA_EXPIRED) {
            waiting_ack = false;
            outbox_mark_backlog(&reports);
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
        snapshot.ts_valid = synced ? 1 : 0;
        if (!synced) unix_s = last_event_s < INT32_MAX ? last_event_s + 1 : 0;
        wear_event_t events[2];
        wear_position_t position = automatic && ready ?
            wear_position(&worker_window, &snapshot) : WEAR_MOVING;
        if (position == WEAR_REST) inhibit_start = false;
        bool pickup = !wearing && !arm_us && !inhibit_start && position == WEAR_AWAY;
        bool putting_down = wearing && automatic_session && ready &&
            (position == WEAR_RETURNING || position == WEAR_REST || wear_handling(&wear, &worker_window));
        wear_tracker_t before_pause = wear;
        int64_t previous_removal_us = removal_us;
        bool fresh_neutral = wear.last_us >= 0 && !wear.state && !wear.candidate;
        bool fresh_nonzero = wear.last_us >= 0 && (wear.state || wear.candidate);
        bool renewed_wear = wearing && automatic_session && ready && !putting_down &&
                            position == WEAR_AWAY && (fresh_neutral || fresh_nonzero);
        bool removal_expired = wear_removal_update(&removal_us, putting_down, renewed_wear, now_us);
        if (removal_expired && !finish) {
            finish = true;
            requested = false;
            wear_pause(&wear);
            ESP_LOGW(TAG, "AUTO OFFBODY TIMEOUT: bounded class 3 after 30 s without renewed wear evidence");
        }
        if (putting_down && wear.last_us != -1) {
            wear_pause(&wear);
            if (save_checkpoint(&relay)) {
                ESP_LOGI(TAG, "WEAR PAUSE: handling or approaching desk pose");
            } else {
                wear = before_pause;
                removal_us = previous_removal_us;
            }
        }
        if (putting_down && position == WEAR_REST && !finish) {
            finish = true;
            requested = false;
            ESP_LOGI(TAG, "AUTO REST: 5 s stable pitch=%d roll=%d variance_g2=%.9f",
                     snapshot.pitch, snapshot.roll, snapshot.variance_g2);
        }
        if (arm_us || pickup) {
            if (ready && snapshot.first_us >= arm_us) {
                char previous_session[13];
                memcpy(previous_session, session_id, sizeof(previous_session));
                bool previous_automatic = automatic_session;
                int64_t previous_arm_us = arm_us;
                new_session(session_id);
                wearing = true;
                automatic_session = pickup;
                arm_us = 0;
                removal_us = 0;
                if (wear_begin_checked(&wear, &worker_window, &snapshot, unix_s, &events[0],
                                       remember_batch, &relay)) {
                    checkpoint_us = now_us;
                    checkpoint_attempt_us = 0;
                    ESP_LOGI(TAG, "WEAR START session=%s fw=" FEATURE_FW " neutral_pitch=%d neutral_roll=%d auto=%d",
                             session_id, wear.neutral_pitch, wear.neutral_roll, automatic_session);
                } else {
                    memcpy(session_id, previous_session, sizeof(previous_session));
                    wearing = false;
                    automatic_session = previous_automatic;
                    arm_us = previous_arm_us;
                    removal_us = previous_removal_us;
                }
            } else if (now_us - last_hint_us > 5000000) {
                last_hint_us = now_us;
                ESP_LOGI(TAG, "WEAR waiting: window=%d time=%d; keep looking ahead", ready, synced);
            }
        } else if (finish) {
            if (!closing.count) {
                closing.count = wear_end(&wear, restored_end_s ? restored_end_s : unix_s,
                                         closing.events);
                closing.next = 0;
                if (!restored_end_s && automatic_session && position == WEAR_REST && closing.count &&
                    closing.events[closing.count - 1].data.posture_class == 3) {
                    feature_snapshot_t *last = &closing.events[closing.count - 1].data;
                    // Report placement only on the actual end marker, not on a pending delta batch.
                    *last = snapshot;
                    last->posture_class = 3;
                    last->bad_duration_s = 0;
                    last->trigger = 1;
                }
            }
            // Each persisted suffix records the next index. A full FIFO can
            // still drain below; no old-session state is discarded on failure.
            while (closing.next < closing.count) {
                unsigned next = closing.next;
                closing.next = next + 1;
                if (!remember_batch(&relay, &closing.events[next], 1)) {
                    closing.next = next;
                    break;
                }
            }
            if (closing.count && closing.next == closing.count) {
                if (wear.state != 3) {
                    closing = (closing_t){0};
                } else {
                    char ended_session[13];
                    memcpy(ended_session, session_id, sizeof(ended_session));
                    closing_t previous_closing = closing;
                    bool previous_automatic = automatic_session;
                    bool previous_inhibit = inhibit_start;
                    closing = (closing_t){0};
                    finish = wearing = false;
                    automatic_session = false;
                    inhibit_start = false;
                    removal_us = 0;
                    new_session(session_id);
                    if (save_checkpoint(&relay)) {
                        restored_end_s = 0;
                        ESP_LOGI(TAG, "WEAR END session=%s ts=%" PRId64, ended_session, last_event_s);
                    } else {
                        memcpy(session_id, ended_session, sizeof(session_id));
                        closing = previous_closing;
                        finish = wearing = true;
                        automatic_session = previous_automatic;
                        inhibit_start = previous_inhibit;
                        removal_us = previous_removal_us;
                    }
                }
            }
        } else if (wearing && ready && !putting_down) {
            unsigned saved_events = wear_step_checked(&wear, &worker_window, &snapshot, unix_s,
                                                      events, remember_batch, &relay);
            if (saved_events) {
                checkpoint_us = now_us;
                checkpoint_attempt_us = 0;
            } else if (wear_checkpoint_due(now_us, checkpoint_us, checkpoint_attempt_us)) {
                checkpoint_attempt_us = now_us;
                if (save_checkpoint(&relay)) checkpoint_us = now_us;
                else ESP_LOGW(TAG, "WEAR RETRY: periodic checkpoint write failed");
            }
            if (power_diagnostics_enabled() && now_us - last_hint_us >= 1000000) {
                last_hint_us = now_us;
                ESP_LOGI(TAG, "WEAR LIVE class=%d candidate=%d pitch=%d roll=%d unreported_ms=%" PRId64,
                         wear.state, wear.candidate, wear.last_match.data.pitch, wear.last_match.data.roll,
                         wear.remainder_us / 1000);
            }
        }

        // Only explicit user sync reserves an NVS rate slot. Do not write flash
        // every time the posture changes. Never charge the same seconds twice.
        if (requested && !arm_us && !finish && !putting_down && !waiting_ack && !reports.front && ready &&
            iotda_is_connected() && (!wearing || wear.candidate == wear.state)) {
            manual_sync_state_t manual_state = {last_sync_s, last_event_s, last_enqueue_us};
            bool saved = manual_sync_step(&wear, wearing, &snapshot, unix_s, now_us,
                                          &manual_state, remember_batch, &relay);
            if (saved) {
                last_sync_s = manual_state.last_sync_s;
                last_event_s = manual_state.last_event_s;
                last_enqueue_us = manual_state.last_enqueue_us;
                if (snapshot.ts_valid) {
                    esp_err_t err = nvs_set_i64(rate_store, "last_sync", last_sync_s);
                    if (err == ESP_OK) err = nvs_commit(rate_store);
                    if (err != ESP_OK) ESP_LOGE(TAG, "Rate reservation failed: %s", esp_err_to_name(err));
                }
            } else if (now_us - last_wait_us >= 5000000) {
                last_wait_us = now_us;
                ESP_LOGI(TAG, "SYNC waiting: rate limit or persistent sink not ready");
            }
            requested = false;
        }

        if (reports.front && !iotda_is_connected()) outbox_mark_backlog(&reports);
        if (reports.front && !waiting_ack && iotda_is_connected() &&
            now_us >= next_attempt_us && (!last_tx_us || now_us - last_tx_us >= 1000000)) {
            const wear_event_t *event = &reports.front->event;
            time_t when = (time_t)event->unix_s;
            struct tm utc;
            char event_time[17];
            bool event_time_valid = true;
            if (event->data.ts_valid) {
                event_time_valid = gmtime_r(&when, &utc) &&
                    strftime(event_time, sizeof(event_time), "%Y%m%dT%H%M%SZ", &utc) == 16;
            }
            if (event_time_valid &&
                features_json_status(json, sizeof(json), &event->data, reports.front->session,
                                     event->unix_s, event->data.ts_valid ? event_time : NULL)) {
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
                    outbox_mark_backlog(&reports);
                    next_attempt_us = now_us + 5000000;
                    ESP_LOGW(TAG, "Report not queued; retry in 5 s");
                }
            } else {
                relay_checkpoint_t checkpoint = make_checkpoint(&relay, last_event_s);
                if (outbox_pop_saved(&reports, &checkpoint, sizeof(checkpoint))) {
                    ++dropped;
                    ESP_LOGE(TAG, "Invalid feature payload; persistent entry discarded explicitly");
                } else {
                    next_attempt_us = now_us + 5000000;
                    ESP_LOGE(TAG, "Invalid feature payload and persistent dequeue failed; retry later");
                }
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
