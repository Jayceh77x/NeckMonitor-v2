#pragma once
#include <stdbool.h>
#include <stddef.h>
#include "esp_err.h"

esp_err_t iotda_start(void);
bool iotda_is_connected(void);
// Copies a QoS1 report into the background MQTT outbox. Returns message ID or -1.
int iotda_enqueue_properties(const char *json, size_t length);
// Only one property report may be outstanding. Shadow queries have their own IDs.
typedef enum { IOTDA_PENDING, IOTDA_ACKED, IOTDA_EXPIRED } iotda_result_t;
iotda_result_t iotda_delivery(int message_id, bool check_outbox);
// Diagnostic query only; reported shadow JSON is logged in base64 chunks.
int iotda_request_shadow(const char *request_id);
