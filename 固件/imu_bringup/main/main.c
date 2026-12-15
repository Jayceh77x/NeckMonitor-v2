#include <inttypes.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#include "driver/i2c_master.h"
#include "esp_err.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "posture.h"
#include "imu_recovery.h"
#include "network.h"
#include "telemetry.h"
#include "power.h"
#ifdef NM_CAPTURE
#include "capture.h"
#include "driver/usb_serial_jtag.h"
#endif

// XIAO ESP32-C3: D4 = GPIO6 (SDA), D5 = GPIO7 (SCL).
#define IMU_SDA GPIO_NUM_6
#define IMU_SCL GPIO_NUM_7
#define IMU_ADDRESS 0x6A // Module SDO connected to GND; unconnected SDO selects 0x6B.
#define WHO_AM_I 0x0F
#define CTRL1_XL 0x10
#define CTRL2_G 0x11
#define CTRL3_C 0x12
#define STATUS_REG 0x1E
#define OUTX_L_G 0x22

static const char *TAG = "imu";

static esp_err_t read_regs(i2c_master_dev_handle_t dev, uint8_t reg,
                           uint8_t *data, size_t length)
{
    return i2c_master_transmit_receive(dev, &reg, 1, data, length, 100);
}

static esp_err_t write_reg(i2c_master_dev_handle_t dev, uint8_t reg, uint8_t value)
{
    const uint8_t data[] = {reg, value};
    return i2c_master_transmit(dev, data, sizeof(data), 100);
}

static int16_t signed_le16(const uint8_t *data)
{
    const uint16_t value = (uint16_t)data[0] | ((uint16_t)data[1] << 8);
    return value < 0x8000 ? (int16_t)value : (int16_t)((int32_t)value - 65536);
}

static esp_err_t init_sensor(i2c_master_dev_handle_t dev)
{
    uint8_t id = 0;
    esp_err_t err = read_regs(dev, WHO_AM_I, &id, 1);
    if (err != ESP_OK) {
        return err;
    }
    ESP_LOGI(TAG, "WHO_AM_I = 0x%02X (expected 0x6A)", id);
    if (id != 0x6A) {
        return ESP_ERR_INVALID_RESPONSE;
    }

    err = write_reg(dev, CTRL3_C, 0x01); // Software reset.
    if (err != ESP_OK) {
        return err;
    }
    bool reset_done = false;
    for (int attempt = 0; attempt < 100; ++attempt) {
        vTaskDelay(pdMS_TO_TICKS(10));
        uint8_t control = 0;
        err = read_regs(dev, CTRL3_C, &control, 1);
        if (err != ESP_OK) {
            return err;
        }
        if ((control & 0x01) == 0) {
            reset_done = true;
            break;
        }
    }
    if (!reset_done) {
        return ESP_ERR_TIMEOUT;
    }

    err = write_reg(dev, CTRL3_C, 0x44); // BDU + register auto-increment.
    if (err != ESP_OK) {
        return err;
    }
    err = write_reg(dev, CTRL1_XL, 0x40); // Accelerometer: 104 Hz, +/-2 g.
    if (err != ESP_OK) {
        return err;
    }
    err = write_reg(dev, CTRL2_G, 0x40); // Gyroscope: 104 Hz, +/-245 dps.
    vTaskDelay(pdMS_TO_TICKS(100));
    return err;
}

void app_main(void)
{
    // Allow the USB console to attach before printing startup diagnostics.
    vTaskDelay(pdMS_TO_TICKS(2000));
    esp_err_t power_err = power_start();
    if (power_err != ESP_OK) {
        ESP_LOGE(TAG, "Power setup failed: %s; power saving not verified", esp_err_to_name(power_err));
        power_set_diagnostics(true);
    }
    esp_err_t network_err = network_start();
    if (network_err != ESP_OK) {
        ESP_LOGW(TAG, "Network startup failed: %s; continuing IMU test", esp_err_to_name(network_err));
    }
    const i2c_master_bus_config_t bus_config = {
        .i2c_port = I2C_NUM_0,
        .sda_io_num = IMU_SDA,
        .scl_io_num = IMU_SCL,
        .clk_source = I2C_CLK_SRC_DEFAULT,
        .glitch_ignore_cnt = 7,
        .flags.enable_internal_pullup = true,
    };
    i2c_master_bus_handle_t bus = NULL;
    ESP_ERROR_CHECK(i2c_new_master_bus(&bus_config, &bus));
    for (uint8_t address = 0x6A; address <= 0x6B; ++address) {
        esp_err_t err = i2c_master_probe(bus, address, 100);
        ESP_LOGI(TAG, "Probe 0x%02X: %s", address, esp_err_to_name(err));
    }
    const i2c_device_config_t device_config = {
        .dev_addr_length = I2C_ADDR_BIT_LEN_7,
        .device_address = IMU_ADDRESS,
        .scl_speed_hz = 100000,
    };
    i2c_master_dev_handle_t dev = NULL;
    ESP_ERROR_CHECK(i2c_master_bus_add_device(bus, &device_config, &dev));
    imu_recovery_t recovery;
    imu_recovery_init(&recovery, esp_timer_get_time());
    esp_err_t err = ESP_OK;
    while (recovery.state != IMU_RECOVERY_FAULT) {
        if (imu_recovery_due(&recovery, esp_timer_get_time())) {
            err = i2c_master_probe(bus, IMU_ADDRESS, 100);
            if (err == ESP_OK) err = init_sensor(dev);
            if (err == ESP_OK) break;
            imu_recovery_fail(&recovery, esp_timer_get_time());
            ESP_LOGE(TAG, "IMU init retry=%u/%u state=%d: %s", recovery.attempts,
                     IMU_RECOVERY_MAX_ATTEMPTS, recovery.state, esp_err_to_name(err));
        }
        vTaskDelay(pdMS_TO_TICKS(100));
    }
    if (recovery.state == IMU_RECOVERY_FAULT)
        ESP_LOGE(TAG, "IMU FAULT: initialization exhausted; network remains active, sampling idle");

    esp_err_t telemetry_err = telemetry_start();
    if (telemetry_err != ESP_OK)
        ESP_LOGW(TAG, "Feature worker unavailable: %s", esp_err_to_name(telemetry_err));
    ESP_LOGI(TAG, "Ready: nominal 20 Hz. Keep the IMU STILL for %d seconds; motion restarts calibration.", POSTURE_CAL_SECONDS);
    ESP_LOGI(TAG, "RESET recalibrates. Starting pose becomes bench zero (not a neck neutral pose).");
    puts("uptime_us,ax_raw,ay_raw,az_raw,gx_raw,gy_raw,gz_raw,calibrated,angle_valid,pitch_deg,roll_deg,pitch_rel_deg,roll_rel_deg,gx_dps,gy_dps,gz_dps,acc_norm_g,acc_usable");
    posture_t posture;
    posture_init(&posture);
    imu_recovery_init(&recovery, esp_timer_get_time());
    int64_t last_hint_us = 0;
    int64_t previous_sample_us = 0, interval_min_us = INT64_MAX, interval_max_us = 0;
    int64_t stats_at_us = esp_timer_get_time();
    uint32_t samples = 0, read_errors = 0, gaps = 0;
    // Keep 20 Hz acquisition ahead of background TLS certificate verification.
    vTaskPrioritySet(NULL, 4);
#ifdef NM_CAPTURE
    bool recording = false;
#endif
    TickType_t last_wake = xTaskGetTickCount();
    while (true) {
        if (recovery.state == IMU_RECOVERY_FAULT && !recovery.awaiting_sample) {
            int64_t fault_now_us = esp_timer_get_time();
            if (imu_recovery_due(&recovery, fault_now_us)) {
                esp_err_t retry_err = init_sensor(dev);
                if (retry_err == ESP_OK) {
                    posture_init(&posture);
                    imu_recovery_restarted(&recovery, esp_timer_get_time());
                    previous_sample_us = 0;
                    last_wake = xTaskGetTickCount();
                    ESP_LOGI(TAG, "IMU low-frequency retry succeeded; awaiting a real sample");
                } else {
                    imu_recovery_fail(&recovery, fault_now_us);
                    ESP_LOGW(TAG, "IMU low-frequency retry failed; next=%" PRId64,
                             recovery.retry_at_us);
                }
                last_hint_us = fault_now_us;
            }
            if (fault_now_us - last_hint_us >= INT64_C(30000000)) {
                last_hint_us = fault_now_us;
                ESP_LOGE(TAG, "IMU FAULT: persistent; low-frequency retry remains armed");
            }
            vTaskDelay(pdMS_TO_TICKS(1000));
            continue;
        }
#ifdef NM_CAPTURE
        // NimBLE's host runs at max-4 and does the Security 1 handshake on this
        // single core. Let the 20 Hz task preempt that work during recording.
        bool active = capture_recording();
        if (active != recording) {
            recording = active;
            vTaskPrioritySet(NULL, recording ? configMAX_PRIORITIES - 3 : 4);
        }
#endif
        uint8_t status = 0;
        err = read_regs(dev, STATUS_REG, &status, 1);
        if (err == ESP_OK && (status & 0x03) == 0x03) {
            // 0x22..0x27 = gyro; 0x28..0x2D = acceleration.
            uint8_t raw[12] = {0};
            err = read_regs(dev, OUTX_L_G, raw, sizeof(raw));
            if (err == ESP_OK) {
                int16_t values[6] = {signed_le16(raw + 6), signed_le16(raw + 8), signed_le16(raw + 10),
                                     signed_le16(raw), signed_le16(raw + 2), signed_le16(raw + 4)};
                float acc[3], gyro[3];
                for (int i = 0; i < 3; ++i) {
                    acc[i] = values[i] * 0.000061f;
                    gyro[i] = values[i + 3] * 0.00875f;
                }
                int64_t now_us = esp_timer_get_time();
                ++samples;
                if (previous_sample_us) {
                    int64_t interval_us = now_us - previous_sample_us;
                    if (interval_us < interval_min_us) interval_min_us = interval_us;
                    if (interval_us > interval_max_us) interval_max_us = interval_us;
                    if (interval_us > 75000 || interval_us <= 0) ++gaps;
                }
                previous_sample_us = now_us;
                imu_recovery_sample(&recovery, now_us);
                bool was_calibrated = posture.calibrated;
                bool valid = posture_update(&posture, acc, gyro, now_us);
#ifdef NM_CAPTURE
                capture_sample_t sample = {
                    .us = now_us, .calibrated = posture.calibrated, .valid = valid,
                    .usable = posture.acc_usable, .norm = posture.acc_norm_g,
                    .angles = {posture.pitch_deg, posture.roll_deg, posture.pitch_rel_deg, posture.roll_rel_deg},
                };
                for (int i = 0; i < 6; ++i) sample.raw[i] = values[i];
                for (int i = 0; i < 3; ++i) sample.gyro[i] = posture.gyro_dps[i];
                capture_feed(&sample);
#endif
                telemetry_feed(acc, posture.pitch_rel_deg, posture.roll_rel_deg, valid, now_us);
                if (!was_calibrated && posture.calibrated) {
                    ESP_LOGI(TAG, "CALIBRATION OK: gyro bias %.4f, %.4f, %.4f dps; bench zero %.2f, %.2f deg",
                             posture.gyro_bias[0], posture.gyro_bias[1], posture.gyro_bias[2],
                             posture.zero_pitch_deg, posture.zero_roll_deg);
                }
                bool diagnostics = power_diagnostics_enabled();
#ifdef NM_CAPTURE
                diagnostics = diagnostics && usb_serial_jtag_is_connected();
#endif
                if (now_us - last_hint_us >= (diagnostics ? INT64_C(1000000) : INT64_C(5000000))) {
                    last_hint_us = now_us;
                    if (!posture.calibrated) {
                        ESP_LOGI(TAG, "CALIBRATING: keep STILL %u/%d seconds (reset if moved)",
                                 posture.samples ? (unsigned)((now_us - posture.window_start_us) / 1000000) : 0,
                                 POSTURE_CAL_SECONDS);
                    } else if (valid && diagnostics) {
                        ESP_LOGI(TAG, "TILT: pitch_rel=%+.2f roll_rel=%+.2f deg | sensor pitch=%+.2f roll=%+.2f | acc_usable=%d",
                                 posture.pitch_rel_deg, posture.roll_rel_deg, posture.pitch_deg,
                                 posture.roll_deg, posture.acc_usable);
                    }
                }
                if (diagnostics) printf("%" PRId64 ",%d,%d,%d,%d,%d,%d,%d,%d,%.3f,%.3f,%.3f,%.3f,%.4f,%.4f,%.4f,%.5f,%d\n",
                       now_us, values[0], values[1], values[2], values[3], values[4], values[5],
                       posture.calibrated, valid,
                       valid ? posture.pitch_deg : NAN, valid ? posture.roll_deg : NAN,
                       valid ? posture.pitch_rel_deg : NAN, valid ? posture.roll_rel_deg : NAN,
                       valid ? posture.gyro_dps[0] : NAN, valid ? posture.gyro_dps[1] : NAN,
                       valid ? posture.gyro_dps[2] : NAN, posture.acc_norm_g, posture.acc_usable);
            }
        }
        if (err != ESP_OK && recovery.state == IMU_RECOVERY_READY) {
            ++read_errors;
            ESP_LOGE(TAG, "Read failed: %s; scheduling soft reset", esp_err_to_name(err));
        }
        int64_t health_now_us = esp_timer_get_time();
        bool stalled = imu_recovery_stalled(&recovery, health_now_us);
        imu_recovery_wait_timeout(&recovery, health_now_us);
        if ((err != ESP_OK || stalled) && imu_recovery_due(&recovery, health_now_us)) {
            if (stalled) ESP_LOGE(TAG, "IMU STALL: no new sample for 3 s; reinitializing");
            esp_err_t recovery_err = init_sensor(dev);
            if (recovery_err == ESP_OK) {
                posture_init(&posture);
                imu_recovery_restarted(&recovery, esp_timer_get_time());
                previous_sample_us = 0;
                last_wake = xTaskGetTickCount();
                ESP_LOGI(TAG, "IMU init succeeded; awaiting a real sample");
            } else {
                imu_recovery_fail(&recovery, health_now_us);
            }
            ESP_LOGW(TAG, "IMU recovery attempt=%u/%u init_err=%s awaiting=%d", recovery.attempts,
                     IMU_RECOVERY_MAX_ATTEMPTS, esp_err_to_name(recovery_err), recovery.awaiting_sample);
            if (recovery.state == IMU_RECOVERY_FAULT && !recovery.awaiting_sample)
                ESP_LOGE(TAG, "IMU FAULT: persistent; low-frequency retry remains armed");
        }
        int64_t stats_now_us = esp_timer_get_time();
        if (stats_now_us - stats_at_us >= INT64_C(30000000)) {
            ESP_LOGI(TAG, "SAMPLE_STATS samples=%" PRIu32 " errors=%" PRIu32
                     " min_us=%" PRId64 " max_us=%" PRId64 " gaps_over75ms=%" PRIu32,
                     samples, read_errors, interval_min_us == INT64_MAX ? 0 : interval_min_us,
                     interval_max_us, gaps);
            stats_at_us = stats_now_us;
        }
        vTaskDelayUntil(&last_wake, pdMS_TO_TICKS(50));
    }
}
