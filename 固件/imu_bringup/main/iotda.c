#include "iotda.h"
#include "network.h"
#include "network_config.h"
#include "power.h"

#include <stdio.h>
#include <string.h>
#include <time.h>
#include "esp_crt_bundle.h"
#include "esp_event.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "mbedtls/base64.h"
#include "mbedtls/md.h"
#include "mqtt_client.h"

static const char *TAG = "iotda";
static EventGroupHandle_t flags;
#define ONLINE BIT0
#define SHADOW_READY BIT1

bool iotda_is_connected(void)
{
    return flags && network_is_connected() && (xEventGroupGetBits(flags) & ONLINE);
}

#if IOTDA_CONFIGURED
static esp_mqtt_client_handle_t client;
static char client_id[96];
static char signed_password[65];
static int shadow_subscription_id = -1;
static bool receiving_shadow;
// A late shadow PUBACK must not overwrite the property PUBACK. Keep a
// short history covering one report plus the three diagnostic queries.
static struct { int id; iotda_result_t result; } receipts[8];
static unsigned receipt_pos;
static portMUX_TYPE ack_lock = portMUX_INITIALIZER_UNLOCKED;

static void log_shadow(esp_mqtt_event_handle_t event)
{
    if (!power_diagnostics_enabled()) { receiving_shadow = false; return; }
    if (event->current_data_offset == 0) {
        const char prefix[] = "$oc/devices/" IOTDA_DEVICE_ID "/sys/shadow/get/response/";
        receiving_shadow = event->topic && event->topic_len >= sizeof(prefix) - 1 &&
                           memcmp(event->topic, prefix, sizeof(prefix) - 1) == 0;
        if (receiving_shadow)
            ESP_LOGI(TAG, "SHADOW_TOPIC topic=%.*s", event->topic_len, event->topic);
    }
    if (!receiving_shadow || !event->data || event->data_len <= 0) return;
    for (int offset = 0; offset < event->data_len; offset += 384) {
        int count = event->data_len - offset;
        if (count > 384) count = 384;
        unsigned char encoded[513];
        size_t length = 0;
        if (mbedtls_base64_encode(encoded, sizeof(encoded), &length,
                (const unsigned char *)event->data + offset, count) == 0) {
            encoded[length] = 0;
            ESP_LOGI(TAG, "SHADOW_CHUNK offset=%d total=%d b64=%s",
                     event->current_data_offset + offset, event->total_data_len, encoded);
        }
    }
    if (event->current_data_offset + event->data_len >= event->total_data_len)
        receiving_shadow = false;
}

static esp_err_t make_password(const char *utc_hour, const char *secret, char out[65])
{
    unsigned char digest[32];
    const mbedtls_md_info_t *sha256 = mbedtls_md_info_from_type(MBEDTLS_MD_SHA256);
    if (!sha256 || mbedtls_md_hmac(sha256, (const unsigned char *)utc_hour, strlen(utc_hour),
                                 (const unsigned char *)secret, strlen(secret), digest) != 0)
        return ESP_FAIL;
    static const char hex[] = "0123456789abcdef";
    for (int i = 0; i < 32; ++i) {
        out[2*i] = hex[digest[i] >> 4];
        out[2*i+1] = hex[digest[i] & 15];
    }
    out[64] = '\0';
    return ESP_OK;
}

static esp_err_t auth_self_test(void)
{
    // Public Huawei test vector, not an actual device credential.
    char result[65];
    if (make_password("2025041401", "12345678", result) != ESP_OK) return ESP_FAIL;
    return strcmp(result, "c75150e6cb841417396819e4d2ee4358a416344a03a083e3a8567074ddec820a") == 0
           ? ESP_OK : ESP_FAIL;
}

static esp_err_t prepare_config(esp_mqtt_client_config_t *config)
{
    int64_t unix_s;
    char hour[16];
    if (network_get_unix_time(&unix_s)) {
        time_t now = (time_t)unix_s;
        struct tm utc;
        if (!gmtime_r(&now, &utc) || strftime(hour, sizeof(hour), "%Y%m%d%H", &utc) != 10)
            return ESP_FAIL;
    } else {
        // ClientID mode _0_0 disables timestamp expiry checks. Keep HMAC and
        // TLS authentication, using a declared epoch-hour fallback only until
        // SNTP becomes available; degraded reports omit event_time.
        memcpy(hour, "1970010100", sizeof("1970010100"));
        ESP_LOGW(TAG, "No valid SNTP time; use contract _0_0 epoch-hour credentials");
    }
    int count = snprintf(client_id, sizeof(client_id), "%s_0_0_%s", IOTDA_DEVICE_ID, hour);
    if (count < 0 || count >= sizeof(client_id)) return ESP_ERR_INVALID_SIZE;
    esp_err_t err = make_password(hour, IOTDA_DEVICE_SECRET, signed_password);
    if (err != ESP_OK) return err;
    *config = (esp_mqtt_client_config_t) {
        .broker.address.hostname = IOTDA_HOST,
        .broker.address.port = 8883,
        .broker.address.transport = MQTT_TRANSPORT_OVER_SSL,
        .broker.verification.crt_bundle_attach = esp_crt_bundle_attach,
        .broker.verification.skip_cert_common_name_check = false,
        .credentials.client_id = client_id,
        .credentials.username = IOTDA_DEVICE_ID,
        .credentials.authentication.password = signed_password,
        .session.keepalive = 120,
        .session.protocol_ver = MQTT_PROTOCOL_V_3_1_1,
        .network.reconnect_timeout_ms = power_is_eco() ? 60000 : 10000,
        .network.timeout_ms = 10000,
        .task.priority = 1,
        .task.stack_size = 8192,
    };
    return ESP_OK;
}

static void mqtt_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    esp_mqtt_event_handle_t event = data;
    // ClientID mode _0_0 disables timestamp validation per the frozen contract.
    // Reuse this boot's matching ClientID/HMAC on reconnect; regenerate on reboot.
    // Avoid reconfiguring a live client from its event callback.
    if (id == MQTT_EVENT_CONNECTED) {
        xEventGroupSetBits(flags, ONLINE);
        ESP_LOGI(TAG, "IOTDA CONNECTED: device=%s TLS verified; posture transport ready", IOTDA_DEVICE_ID);
        shadow_subscription_id = esp_mqtt_client_subscribe(client,
                "$oc/devices/" IOTDA_DEVICE_ID "/sys/shadow/get/response/#", 1);
        if (shadow_subscription_id < 0) ESP_LOGW(TAG, "Shadow subscription could not be queued");
    } else if (id == MQTT_EVENT_SUBSCRIBED) {
        if (event->msg_id == shadow_subscription_id && event->data &&
            event->data_len > 0 && (unsigned char)event->data[0] != 0x80) {
            xEventGroupSetBits(flags, SHADOW_READY);
            ESP_LOGI(TAG, "SHADOW SUBSCRIBED msg_id=%d", event->msg_id);
        } else {
            ESP_LOGW(TAG, "Shadow subscription not confirmed msg_id=%d", event->msg_id);
        }
    } else if (id == MQTT_EVENT_PUBLISHED || id == MQTT_EVENT_DELETED) {
        portENTER_CRITICAL(&ack_lock);
        unsigned slot = receipt_pos++ % 8;
        receipts[slot].id = event->msg_id;
        receipts[slot].result = id == MQTT_EVENT_PUBLISHED ? IOTDA_ACKED : IOTDA_EXPIRED;
        portEXIT_CRITICAL(&ack_lock);
        if (id == MQTT_EVENT_PUBLISHED) ESP_LOGI(TAG, "PUBACK msg_id=%d", event->msg_id);
        else ESP_LOGW(TAG, "MQTT expired msg_id=%d", event->msg_id);
    } else if (id == MQTT_EVENT_DATA) {
        log_shadow(event);
    } else if (id == MQTT_EVENT_DISCONNECTED) {
        xEventGroupClearBits(flags, ONLINE | SHADOW_READY);
        receiving_shadow = false;
        ESP_LOGW(TAG, "IoTDA disconnected; MQTT background retry enabled");
    } else if (id == MQTT_EVENT_ERROR) {
        xEventGroupClearBits(flags, ONLINE | SHADOW_READY);
        if (event->error_handle) {
            ESP_LOGW(TAG, "MQTT error type=%d connack=%d tls=0x%x stack=0x%x socket=%d",
                     event->error_handle->error_type, event->error_handle->connect_return_code,
                     event->error_handle->esp_tls_last_esp_err, event->error_handle->esp_tls_stack_err,
                     event->error_handle->esp_transport_sock_errno);
        }
    }
}
#endif

esp_err_t iotda_start(void)
{
#if !IOTDA_CONFIGURED
    ESP_LOGI(TAG, "IoTDA disabled: original device credentials are not configured");
    return ESP_OK;
#else
    if (client) return ESP_ERR_INVALID_STATE;
    if (!network_is_connected()) return ESP_ERR_INVALID_STATE;
    if (auth_self_test() != ESP_OK) {
        ESP_LOGE(TAG, "Public HMAC authentication self-test failed");
        return ESP_FAIL;
    }
    ESP_LOGI(TAG, "AUTH SELFTEST OK: public HMAC vector verified");
    esp_mqtt_client_config_t config;
    esp_err_t err = prepare_config(&config);
    if (err != ESP_OK) return err;
    if (!flags) flags = xEventGroupCreate();
    if (!flags) return ESP_ERR_NO_MEM;
    client = esp_mqtt_client_init(&config);
    if (!client) return ESP_ERR_NO_MEM;
    err = esp_mqtt_client_register_event(client, ESP_EVENT_ANY_ID, mqtt_event, NULL);
    if (err == ESP_OK) err = esp_mqtt_client_start(client);
    if (err != ESP_OK) {
        esp_mqtt_client_destroy(client);
        client = NULL;
        return err;
    }
    ESP_LOGI(TAG, "MQTTS started: CA bundle and hostname validation enabled");
    return ESP_OK;
#endif
}

int iotda_enqueue_properties(const char *json, size_t length)
{
#if IOTDA_CONFIGURED
    if (!iotda_is_connected() || !json || length == 0 || length >= 1024) return -1;
    // Drop old receipts BEFORE enqueueing, including when a message ID is reused.
    // A very fast broker can acknowledge before enqueue returns.
    portENTER_CRITICAL(&ack_lock);
    memset(receipts, 0, sizeof(receipts));
    receipt_pos = 0;
    portEXIT_CRITICAL(&ack_lock);
    return esp_mqtt_client_enqueue(client,
            "$oc/devices/" IOTDA_DEVICE_ID "/sys/properties/report",
            json, (int)length, 1, 0, true);
#else
    (void)json;
    (void)length;
    return -1;
#endif
}

iotda_result_t iotda_delivery(int message_id, bool check_outbox)
{
    iotda_result_t result = IOTDA_PENDING;
#if IOTDA_CONFIGURED
    // Existing SDK configs may omit MQTT_EVENT_DELETED. Only retry after
    // the SDK releases the message, never in parallel with its QoS1 retry.
    bool empty = check_outbox && client && esp_mqtt_client_get_outbox_size(client) == 0;
    portENTER_CRITICAL(&ack_lock);
    for (unsigned i = 0; i < 8; ++i) {
        if (message_id > 0 && receipts[i].id == message_id) {
            result = receipts[i].result;
            break;
        }
    }
    portEXIT_CRITICAL(&ack_lock);
    if (empty && result == IOTDA_PENDING) result = IOTDA_EXPIRED;
#endif
    return result;
}

int iotda_request_shadow(const char *request_id)
{
#if IOTDA_CONFIGURED
    if (!iotda_is_connected() || !(xEventGroupGetBits(flags) & SHADOW_READY) || !request_id)
        return -1;
    size_t length = strlen(request_id);
    if (length == 0 || length > 32 || strspn(request_id, "0123456789abcdef") != length)
        return -1;
    char topic[160];
    int count = snprintf(topic, sizeof(topic),
            "$oc/devices/%s/sys/shadow/get/request_id=%s", IOTDA_DEVICE_ID, request_id);
    if (count < 0 || count >= sizeof(topic)) return -1;
    return esp_mqtt_client_enqueue(client, topic, "{\"service_id\":\"posture\"}", 0, 1, 0, true);
#else
    (void)request_id;
    return -1;
#endif
}
