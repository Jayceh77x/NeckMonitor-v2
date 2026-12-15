#pragma once

#include <stdbool.h>
#include <stdint.h>

#define IMU_RECOVERY_MAX_ATTEMPTS 5U
#define IMU_RECOVERY_DELAY_US INT64_C(1000000)
#define IMU_STALL_TIMEOUT_US INT64_C(3000000)
#define IMU_FAULT_RETRY_US INT64_C(300000000)

typedef enum {
    IMU_RECOVERY_READY,
    IMU_RECOVERY_WAITING,
    IMU_RECOVERY_FAULT,
} imu_recovery_state_t;

typedef struct {
    imu_recovery_state_t state;
    unsigned attempts;
    int64_t retry_at_us;
    int64_t last_sample_us;
    bool awaiting_sample;
} imu_recovery_t;

void imu_recovery_init(imu_recovery_t *recovery, int64_t now_us);
void imu_recovery_fail(imu_recovery_t *recovery, int64_t now_us);
void imu_recovery_restarted(imu_recovery_t *recovery, int64_t now_us);
void imu_recovery_wait_timeout(imu_recovery_t *recovery, int64_t now_us);
void imu_recovery_sample(imu_recovery_t *recovery, int64_t now_us);
bool imu_recovery_stalled(const imu_recovery_t *recovery, int64_t now_us);
bool imu_recovery_due(const imu_recovery_t *recovery, int64_t now_us);