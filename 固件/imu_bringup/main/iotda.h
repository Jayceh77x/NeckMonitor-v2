#pragma once
#include <stdbool.h>
#include <stddef.h>
#include "esp_err.h"

esp_err_t iotda_start(void);
bool iotda_is_connected(void);
// Copies a QoS1 report into the background MQTT outbox. Returns message ID or -1.
int iotda_enqueue_properties(const char *json, size_t length);
bool iotda_properties_acked(int message_id);
// Diagnostic query only; reported shadow JSON is logged in base64 chunks.
int iotda_request_shadow(const char *request_id);
