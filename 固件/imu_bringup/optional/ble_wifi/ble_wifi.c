#include "ble_wifi.h"

#include <stdatomic.h>
#include <stdio.h>
#include <string.h>

#include "driver/gpio.h"
#include "esp_check.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_wifi.h"
#include "network_provisioning/manager.h"
#include "network_provisioning/scheme_ble.h"
#include "nvs.h"
#ifdef NM_CAPTURE
#include "capture.h"
static bool wake_button, record_button;
static atomic_bool toggle_wear;

bool ble_wifi_take_wear_toggle(void)
{
    return atomic_exchange(&toggle_wear, false);
}
#endif

static const char *TAG = "ble_wifi";
static const char *NVS_NAMESPACE = "nm_wifi";
static const char *NVS_KEY = "sta_v1";

// XIAO ESP32-C3 BOOT is wired to GPIO9. The button is used only after boot.
#define BUTTON GPIO_NUM_9
#define HOLD_US INT64_C(3000000)
#define WINDOW_US INT64_C(180000000)
#define FAILURE_GRACE_US INT64_C(6000000)

enum {
    CREDENTIALS_RECEIVED = 1U << 0,
    CONNECTION_FAILED = 1U << 1,
    CONNECTION_SUCCEEDED = 1U << 2,
    SESSION_ENDED = 1U << 3,
};

// Store only the two credential fields, independent of the SDK config ABI.
typedef struct {
    uint8_t ssid[32];
    uint8_t password[64];
} saved_station_t;

static wifi_config_t normal_station;
static atomic_uint events;
static const char *proof_of_possession;
static char advertised_name[20];
static bool first_session, active, success, stopping;
static bool held;
static int64_t pressed_at, stop_at, reset_at;

static void load_station(wifi_config_t *station)
{
    nvs_handle_t store;
    esp_err_t err = nvs_open(NVS_NAMESPACE, NVS_READONLY, &store);
    if (err == ESP_ERR_NVS_NOT_FOUND) return;
    if (err == ESP_OK) {
        saved_station_t saved;
        size_t size = sizeof(saved);
        err = nvs_get_blob(store, NVS_KEY, &saved, &size);
        nvs_close(store);
        if (err == ESP_ERR_NVS_NOT_FOUND) return;
        if (err == ESP_OK && size == sizeof(saved) && saved.ssid[0]) {
            memset(station, 0, sizeof(*station));
            memcpy(station->sta.ssid, saved.ssid, sizeof(saved.ssid));
            memcpy(station->sta.password, saved.password, sizeof(saved.password));
            station->sta.threshold.authmode = saved.password[0] ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN;
            ESP_LOGI(TAG, "Using saved Wi-Fi configuration");
            return;
        }
    }
    ESP_LOGW(TAG, "Saved Wi-Fi configuration unavailable (%s); using demo settings if present",
             esp_err_to_name(err));
}

static esp_err_t save_connected_station(void)
{
    wifi_config_t station;
    ESP_RETURN_ON_ERROR(esp_wifi_get_config(WIFI_IF_STA, &station), TAG, "Read connected station");
    if (!station.sta.ssid[0]) return ESP_ERR_INVALID_STATE;
    saved_station_t saved;
    memcpy(saved.ssid, station.sta.ssid, sizeof(saved.ssid));
    memcpy(saved.password, station.sta.password, sizeof(saved.password));
    normal_station = station;
    nvs_handle_t store;
    ESP_RETURN_ON_ERROR(nvs_open(NVS_NAMESPACE, NVS_READWRITE, &store), TAG, "Open Wi-Fi storage");
    esp_err_t err = nvs_set_blob(store, NVS_KEY, &saved, sizeof(saved));
    if (err == ESP_OK) err = nvs_commit(store);
    nvs_close(store);
    return err;
}

static void provisioning_event(void *arg, esp_event_base_t base, int32_t event, void *data)
{
    unsigned flag;
    switch (event) {
    case NETWORK_PROV_WIFI_CRED_RECV:
        flag = CREDENTIALS_RECEIVED;
        break;
    case NETWORK_PROV_WIFI_CRED_FAIL:
        flag = CONNECTION_FAILED;
        break;
    case NETWORK_PROV_WIFI_CRED_SUCCESS:
        flag = CONNECTION_SUCCEEDED;
        break;
    case NETWORK_PROV_END:
        flag = SESSION_ENDED;
        break;
    default:
        return;
    }
    atomic_fetch_or_explicit(&events, flag, memory_order_release);
}

esp_err_t ble_wifi_init(const char *pop, wifi_config_t *station)
{
    gpio_config_t input = {
        .pin_bit_mask = UINT64_C(1) << BUTTON,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
    };
    ESP_RETURN_ON_ERROR(gpio_config(&input), TAG, "Configure BOOT button");
    uint8_t mac[6];
    ESP_RETURN_ON_ERROR(esp_read_mac(mac, ESP_MAC_WIFI_STA), TAG, "Read device MAC");
    snprintf(advertised_name, sizeof(advertised_name), "PROV_NM_%02X%02X%02X", mac[3], mac[4], mac[5]);
    proof_of_possession = pop;
    // The SDK manager can log credentials at debug level.
    esp_log_level_set("network_prov_mgr", ESP_LOG_INFO);
    ESP_RETURN_ON_ERROR(esp_event_handler_register(NETWORK_PROV_EVENT, ESP_EVENT_ANY_ID,
                                                   provisioning_event, NULL), TAG, "Register provisioning events");
    load_station(station);
    normal_station = *station;
    first_session = !normal_station.sta.ssid[0];
#ifdef NM_CAPTURE
    // Recording must be available offline, even on a board without a saved AP.
    // Holding BOOT for >= 3 s still opens the original Wi-Fi setup.
    first_session = false;
    ESP_RETURN_ON_ERROR(capture_init(pop, advertised_name + 8), TAG, "Start offline capture");
#endif
    return ESP_OK;
}

static bool button_requests_setup(int64_t now)
{
    if (gpio_get_level(BUTTON) == 0) {
        if (!held) pressed_at = now;
        held = true;
        return false;
    }
    bool requested = held && now - pressed_at >= HOLD_US;
#ifdef NM_CAPTURE
    wake_button = held && now - pressed_at < 700000;
    record_button = held && now - pressed_at >= 1000000 && now - pressed_at <= 2200000;
#endif
    held = false;
    return requested;
}

static esp_err_t start_session(int64_t now)
{
    network_prov_mgr_config_t config = {
        .scheme = network_prov_scheme_ble,
        // Keep the controller memory reusable for another session this boot.
        .scheme_event_handler = NETWORK_PROV_EVENT_HANDLER_NONE,
        .app_event_handler = NETWORK_PROV_EVENT_HANDLER_NONE,
        .network_prov_wifi_conn_cfg = { .wifi_conn_attempts = 3 },
    };
    atomic_store_explicit(&events, 0, memory_order_relaxed);
    ESP_RETURN_ON_ERROR(network_prov_mgr_init(config), TAG, "Initialize provisioning manager");
    esp_err_t err = network_prov_mgr_start_provisioning(NETWORK_PROV_SECURITY_1,
                                                        proof_of_possession, advertised_name, NULL);
    if (err != ESP_OK) {
        network_prov_mgr_deinit();
        return err;
    }
    active = true;
    success = stopping = false;
    stop_at = now + WINDOW_US;
    reset_at = 0;
    ESP_LOGI(TAG, "BLE_WIFI_READY name=%s window_s=180", advertised_name);
    return ESP_OK;
}

static bool restore_station(void)
{
    // Ignore any candidate the SDK driver may have written before association.
    esp_wifi_disconnect();
    esp_err_t err = esp_wifi_set_storage(WIFI_STORAGE_RAM);
    if (err == ESP_OK) err = esp_wifi_set_config(WIFI_IF_STA, &normal_station);
    if (err == ESP_OK && !normal_station.sta.ssid[0]) {
        esp_wifi_stop();
        return false;
    }
    if (err == ESP_OK) err = esp_wifi_start();
    if (err != ESP_OK) ESP_LOGW(TAG, "Restore Wi-Fi configuration: %s", esp_err_to_name(err));
    return err == ESP_OK;
}

bool ble_wifi_poll(int64_t now, bool *reconnect)
{
    *reconnect = false;
    bool requested = button_requests_setup(now);
#ifdef NM_CAPTURE
    if (!active && !first_session) {
        if (requested) requested = capture_allow_provision();
        else {
            // A second short tap starts/ends wear mode without a USB console.
            // Single tap, record hold and provisioning hold retain their roles.
            static int64_t last_tap;
            if (wake_button && last_tap && now - last_tap >= 200000 && now - last_tap <= 900000) {
                atomic_store(&toggle_wear, true);
                last_tap = 0;
                wake_button = false;
            } else if (wake_button) last_tap = now;
            capture_poll(wake_button, record_button);
        }
    }
    wake_button = record_button = false;
#endif
    if (!active && (first_session || requested)) {
        first_session = false;
        esp_err_t err = start_session(now);
        if (err != ESP_OK) {
            ESP_LOGW(TAG, "BLE_WIFI_START_FAILED: %s", esp_err_to_name(err));
            *reconnect = restore_station();
            return *reconnect;
        }
    }
    if (!active) return normal_station.sta.ssid[0] != 0;

    unsigned pending = atomic_exchange_explicit(&events, 0, memory_order_acquire);
    if (pending & CREDENTIALS_RECEIVED) reset_at = 0;
    if (pending & CONNECTION_FAILED) {
        // Let the phone read the failure before reopening the session for retry.
        reset_at = now + FAILURE_GRACE_US;
        ESP_LOGI(TAG, "BLE_WIFI_REJECTED; retry with new credentials");
    }
    if (pending & CONNECTION_SUCCEEDED) {
        reset_at = 0;
        success = true;
        if (stop_at < now + FAILURE_GRACE_US) stop_at = now + FAILURE_GRACE_US;
        esp_err_t err = save_connected_station();
        if (err == ESP_OK) ESP_LOGI(TAG, "BLE_WIFI_SAVED");
        else ESP_LOGE(TAG, "BLE_WIFI_SAVE_FAILED: %s", esp_err_to_name(err));
    }
    if (pending & SESSION_ENDED) {
        network_prov_mgr_deinit();
        active = false;
        if (success) {
            esp_err_t err = esp_wifi_set_storage(WIFI_STORAGE_RAM);
            if (err != ESP_OK) ESP_LOGW(TAG, "Set Wi-Fi storage: %s", esp_err_to_name(err));
            return normal_station.sta.ssid[0] != 0;
        }
        *reconnect = restore_station();
        return *reconnect;
    }
    if (!stopping && now >= stop_at) {
        stopping = true;
        network_prov_mgr_stop_provisioning();
    } else if (!stopping && reset_at && now >= reset_at) {
        reset_at = 0;
        esp_err_t err = network_prov_mgr_reset_wifi_sm_state_on_failure();
        if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) {
            ESP_LOGW(TAG, "BLE Wi-Fi retry reset: %s", esp_err_to_name(err));
        }
    }
    return false;
}
