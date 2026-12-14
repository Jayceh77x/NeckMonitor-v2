#pragma once

#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
#include "esp_wifi_types.h"

// Initialize after NVS, the default event loop and esp_wifi_init. Overrides
// the demo station config with credentials that previously obtained an IP.
esp_err_t ble_wifi_init(const char *pop, wifi_config_t *station);

// Called only by the network task. While false, the normal Wi-Fi retry loop
// must leave the station to the provisioning manager.
bool ble_wifi_poll(int64_t now_us, bool *reconnect);

#ifdef NM_CAPTURE
bool ble_wifi_take_wear_toggle(void);
#endif
