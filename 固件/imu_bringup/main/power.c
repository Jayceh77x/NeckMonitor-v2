#include "power.h"
#include <stdatomic.h>
#include <stdio.h>
#include "driver/usb_serial_jtag.h"
#include "esp_log.h"
#include "esp_pm.h"
#include "sdkconfig.h"

#if CONFIG_NM_PROFILE_ECO
#if !CONFIG_PM_ENABLE || !CONFIG_FREERTOS_USE_TICKLESS_IDLE || !CONFIG_USJ_NO_AUTO_LS_ON_CONNECTION
#error "Eco requires PM, tickless idle, and the USB connection light-sleep guard"
#endif
static atomic_bool diagnostics = false;
#else
static atomic_bool diagnostics = true;
#endif
static const char *TAG = "power";

bool power_is_eco(void)
{
#if CONFIG_NM_PROFILE_ECO
    return true;
#else
    return false;
#endif
}

bool power_diagnostics_enabled(void)
{
    return atomic_load_explicit(&diagnostics, memory_order_relaxed);
}

void power_set_diagnostics(bool enabled)
{
    atomic_store_explicit(&diagnostics, enabled, memory_order_relaxed);
    ESP_LOGI(TAG, "POWER DIAGNOSTICS=%d; v=enable CSV/shadow, q=quiet, p=PM status; s=sync", enabled);
}

esp_err_t power_start(void)
{
#if CONFIG_PM_ENABLE
    const esp_pm_config_t config = {
        .max_freq_mhz = 160,
        .min_freq_mhz = power_is_eco() ? 40 : 160,
        // Latch USB presence at boot. Host suspend can otherwise release the
        // SDK USB lock and leave the native console unreachable after sleep.
        // Independent-power sleep needs a fresh boot without a USB host.
        .light_sleep_enable = power_is_eco() && !usb_serial_jtag_is_connected(),
    };
    esp_err_t err = esp_pm_configure(&config);
    if (err != ESP_OK) return err;
#else
    if (power_is_eco()) return ESP_ERR_NOT_SUPPORTED;
#endif
    power_print_status();
    ESP_LOGI(TAG, "USB at boot=%d; USB boot keeps automatic light sleep disabled until restart",
             usb_serial_jtag_is_connected());
    return ESP_OK;
}

void power_print_status(void)
{
#if CONFIG_PM_ENABLE
    esp_pm_config_t config;
    if (esp_pm_get_configuration(&config) == ESP_OK) {
        ESP_LOGI(TAG, "POWER PROFILE=%s min_mhz=%d max_mhz=%d auto_light_sleep=%d diagnostics=%d",
                 power_is_eco() ? "eco" : "debug", config.min_freq_mhz, config.max_freq_mhz,
                 config.light_sleep_enable, power_diagnostics_enabled());
    }
    esp_pm_dump_locks(stdout);
#else
    ESP_LOGI(TAG, "POWER PROFILE=debug PM disabled diagnostics=%d", power_diagnostics_enabled());
#endif
}
