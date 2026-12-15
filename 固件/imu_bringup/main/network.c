#include "network.h"
#include "network_config.h"
#include "iotda.h"
#include "power.h"

#include <inttypes.h>
#include <string.h>
#include <time.h>
#include "esp_check.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_netif_sntp.h"
#include "esp_sntp.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "nvs_flash.h"

#if NETWORK_BLE_CONFIGURED
#include "ble_wifi.h"
#endif

static const char *TAG = "network";
static EventGroupHandle_t state;
static esp_netif_t *station_netif;
#define CONNECTED BIT0
#define TIME_SYNCED BIT1
#define CONNECT_REQUEST BIT2
#define SNTP_REQUEST BIT3

bool network_is_connected(void)
{
    if (!state || !station_netif || !(xEventGroupGetBits(state) & CONNECTED)
        || !esp_netif_is_netif_up(station_netif)) return false;
    esp_netif_ip_info_t ip;
    return esp_netif_get_ip_info(station_netif, &ip) == ESP_OK && ip.ip.addr != 0;
}

bool network_get_unix_time(int64_t *seconds)
{
    if (!state || !(xEventGroupGetBits(state) & TIME_SYNCED)) return false;
    time_t now = time(NULL);
    if (now < INT64_C(1700000000) || now > INT32_MAX) return false;
    if (seconds) *seconds = (int64_t)now;
    return true;
}

#if NETWORK_CONFIGURED || NETWORK_BLE_CONFIGURED
static void sync_notification(struct timeval *tv)
{
    if (tv->tv_sec < INT64_C(1700000000) || tv->tv_sec > INT32_MAX) {
        xEventGroupClearBits(state, TIME_SYNCED);
        ESP_LOGW(TAG, "SNTP returned an out-of-range time; ts_valid stays 0");
        return;
    }
    xEventGroupSetBits(state, TIME_SYNCED);
    char utc[32];
    struct tm tm_utc;
    time_t now = tv->tv_sec;
    gmtime_r(&now, &tm_utc);
    strftime(utc, sizeof(utc), "%Y-%m-%dT%H:%M:%SZ", &tm_utc);
    ESP_LOGI(TAG, "TIME SYNC OK: UTC=%s unix=%" PRId64 " ts_valid=1", utc, (int64_t)now);
}

static void wifi_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        xEventGroupSetBits(state, CONNECT_REQUEST);
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        const wifi_event_sta_disconnected_t *event = data;
        xEventGroupClearBits(state, CONNECTED);
        xEventGroupSetBits(state, CONNECT_REQUEST);
        ESP_LOGW(TAG, "Wi-Fi disconnected (reason=%u); background retry enabled", event->reason);
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        const ip_event_got_ip_t *event = data;
        xEventGroupClearBits(state, CONNECT_REQUEST);
        xEventGroupSetBits(state, CONNECTED | SNTP_REQUEST);
        ESP_LOGI(TAG, "WIFI CONNECTED: IPv4=" IPSTR, IP2STR(&event->ip_info.ip));
    } else if (base == IP_EVENT && id == IP_EVENT_STA_LOST_IP) {
        xEventGroupClearBits(state, CONNECTED);
        xEventGroupSetBits(state, CONNECT_REQUEST);
        ESP_LOGW(TAG, "Wi-Fi lost its IP lease; active background reconnect requested");
    }
}

static void network_task(void *arg)
{
    bool mqtt_started = false;
    unsigned retry_seconds = 1;
    int64_t retry_at = 0, hint_at = 0, mqtt_retry_at = 0;
    int64_t next_sync_try = 0;
    unsigned sync_attempt = 0;
    for (;;) {
        int64_t now = esp_timer_get_time();
#if NETWORK_BLE_CONFIGURED
        bool reconnect;
        if (!ble_wifi_poll(now, &reconnect)) {
            retry_seconds = 1;
            retry_at = 0;
            vTaskDelay(pdMS_TO_TICKS(250));
            continue;
        }
        if (reconnect) xEventGroupSetBits(state, CONNECT_REQUEST);
#endif
        if (network_is_connected()) {
            retry_seconds = 1;
            retry_at = 0;
            EventBits_t request = xEventGroupWaitBits(state, SNTP_REQUEST, pdTRUE, pdFALSE, 0);
            if (request & SNTP_REQUEST) sync_attempt = 0;
            if ((request & SNTP_REQUEST) ||
                (!network_get_unix_time(NULL) && now >= next_sync_try)) {
                // Avoid long initial backoff on a hotspot that lost the first
                // DNS/UDP exchanges. Respect a project-specific NTP server.
                bool fallback = (sync_attempt++ % 2) && !strcmp(NETWORK_NTP_SERVER, "ntp.aliyun.com");
                esp_sntp_setservername(0, fallback ? "ntp1.aliyun.com" : NETWORK_NTP_SERVER);
                next_sync_try = now + INT64_C(30000000);
                esp_err_t err = esp_netif_sntp_start();
                if (err == ESP_OK) ESP_LOGI(TAG, "SNTP started; attempt=%u fallback=%d", sync_attempt, fallback);
                else {
                    ESP_LOGW(TAG, "SNTP start failed: %s", esp_err_to_name(err));
                    next_sync_try = now + INT64_C(5000000);
                }
            }
            if (!mqtt_started && now >= mqtt_retry_at) {
                esp_err_t err = iotda_start();
                mqtt_started = err == ESP_OK;
                if (err != ESP_OK) {
                    ESP_LOGW(TAG, "IoTDA startup failed: %s; sensor loop continues", esp_err_to_name(err));
                    mqtt_retry_at = now + INT64_C(15000000);
                }
            }
        } else if (now >= retry_at) {
            EventBits_t request = xEventGroupWaitBits(state, CONNECT_REQUEST, pdTRUE, pdFALSE, 0);
            if ((request & CONNECT_REQUEST) && !(request & CONNECTED)) {
                esp_err_t err = esp_wifi_connect();
                retry_at = now + retry_seconds * INT64_C(1000000);
                unsigned cap = power_is_eco() ? 300 : 30;
                retry_seconds = retry_seconds > cap / 2 ? cap : retry_seconds * 2;
                if (err != ESP_OK) {
                    ESP_LOGW(TAG, "Wi-Fi connect request: %s", esp_err_to_name(err));
                    xEventGroupSetBits(state, CONNECT_REQUEST);
                }
            }
        }
        if (now >= hint_at) {
            hint_at = now + (power_is_eco() ? INT64_C(30000000) : INT64_C(15000000));
            int64_t unix_s;
            ESP_LOGI(TAG, "STATUS wifi=%d ts_valid=%d mqtt=%d", network_is_connected(),
                     network_get_unix_time(&unix_s), iotda_is_connected());
        }
#ifdef NM_CAPTURE
        // Distinguish a tap (wake the recorder) from hold-to-record and Wi-Fi setup.
        vTaskDelay(pdMS_TO_TICKS(100));
#else
        vTaskDelay(pdMS_TO_TICKS(500));
#endif
    }
}
#endif

esp_err_t network_start(void)
{
#if !NETWORK_CONFIGURED && !NETWORK_BLE_CONFIGURED
    ESP_LOGW(TAG, "Wi-Fi disabled: provide the ignored local .env and rebuild");
    return ESP_OK;
#else
    if (state) return ESP_ERR_INVALID_STATE;
    state = xEventGroupCreate();
    if (!state) return ESP_ERR_NO_MEM;
    // Do not erase NVS automatically: future device identity may be stored there.
    ESP_RETURN_ON_ERROR(nvs_flash_init(), TAG, "NVS init failed");
    ESP_RETURN_ON_ERROR(esp_netif_init(), TAG, "netif init failed");
    ESP_RETURN_ON_ERROR(esp_event_loop_create_default(), TAG, "event loop init failed");
    station_netif = esp_netif_create_default_wifi_sta();
    if (!station_netif) return ESP_ERR_NO_MEM;
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    ESP_RETURN_ON_ERROR(esp_wifi_init(&init), TAG, "Wi-Fi init failed");
    // IDF already defaults to MIN_MODEM; make the actual setting explicit and observable.
    ESP_RETURN_ON_ERROR(esp_wifi_set_ps(WIFI_PS_MIN_MODEM), TAG, "Wi-Fi power save failed");
    wifi_ps_type_t ps;
    ESP_RETURN_ON_ERROR(esp_wifi_get_ps(&ps), TAG, "Wi-Fi power save readback failed");
    ESP_LOGI(TAG, "Wi-Fi PS=%d (MIN_MODEM=%d); retry_cap_s=%d", ps, WIFI_PS_MIN_MODEM,
             power_is_eco() ? 300 : 30);
    // The static fallback stays in RAM. The BLE manager temporarily manages storage.
    ESP_RETURN_ON_ERROR(esp_wifi_set_storage(WIFI_STORAGE_RAM), TAG, "Wi-Fi storage failed");
    ESP_RETURN_ON_ERROR(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_event, NULL), TAG, "Wi-Fi handler failed");
    ESP_RETURN_ON_ERROR(esp_event_handler_register(IP_EVENT, ESP_EVENT_ANY_ID, wifi_event, NULL), TAG, "IP handler failed");
    esp_sntp_config_t sntp = ESP_NETIF_SNTP_DEFAULT_CONFIG(NETWORK_NTP_SERVER);
    sntp.start = false;
    sntp.sync_cb = sync_notification;
    ESP_RETURN_ON_ERROR(esp_netif_sntp_init(&sntp), TAG, "SNTP init failed");
    wifi_config_t config = {0};
    memcpy(config.sta.ssid, NETWORK_WIFI_SSID, sizeof(NETWORK_WIFI_SSID) - 1);
    memcpy(config.sta.password, NETWORK_WIFI_PASSWORD, sizeof(NETWORK_WIFI_PASSWORD) - 1);
    config.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;
#if NETWORK_BLE_CONFIGURED
    ESP_RETURN_ON_ERROR(ble_wifi_init(NETWORK_BLE_POP, &config), TAG, "BLE Wi-Fi setup failed");
#endif
    ESP_RETURN_ON_ERROR(esp_wifi_set_mode(WIFI_MODE_STA), TAG, "Wi-Fi mode failed");
    ESP_RETURN_ON_ERROR(esp_wifi_set_config(WIFI_IF_STA, &config), TAG, "Wi-Fi config failed");
    ESP_RETURN_ON_ERROR(esp_wifi_start(), TAG, "Wi-Fi start failed");
    if (xTaskCreate(network_task, "network", 4096, NULL, 2, NULL) != pdPASS) return ESP_ERR_NO_MEM;
    ESP_LOGI(TAG, "Wi-Fi station ready; sensor loop continues");
    return ESP_OK;
#endif
}
