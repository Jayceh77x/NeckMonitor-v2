#include "imu_recovery.h"

void imu_recovery_init(imu_recovery_t *recovery, int64_t now_us)
{
    if (!recovery) return;
    *recovery = (imu_recovery_t){.state = IMU_RECOVERY_READY, .last_sample_us = now_us};
}

void imu_recovery_fail(imu_recovery_t *recovery, int64_t now_us)
{
    if (!recovery) return;
    recovery->awaiting_sample = false;
    if (recovery->attempts < IMU_RECOVERY_MAX_ATTEMPTS) ++recovery->attempts;
    if (recovery->attempts >= IMU_RECOVERY_MAX_ATTEMPTS) {
        recovery->state = IMU_RECOVERY_FAULT;
        recovery->retry_at_us = now_us + IMU_FAULT_RETRY_US;
        return;
    }
    recovery->state = IMU_RECOVERY_WAITING;
    recovery->retry_at_us = now_us + IMU_RECOVERY_DELAY_US;
}

void imu_recovery_restarted(imu_recovery_t *recovery, int64_t now_us)
{
    if (!recovery) return;
    recovery->last_sample_us = now_us;
    recovery->awaiting_sample = true;
    if (recovery->attempts >= IMU_RECOVERY_MAX_ATTEMPTS) {
        recovery->state = IMU_RECOVERY_FAULT;
        recovery->retry_at_us = INT64_MAX;
    } else {
        recovery->state = IMU_RECOVERY_WAITING;
        recovery->retry_at_us = now_us + IMU_RECOVERY_DELAY_US;
    }
}

void imu_recovery_wait_timeout(imu_recovery_t *recovery, int64_t now_us)
{
    if (!recovery || !recovery->awaiting_sample || !imu_recovery_stalled(recovery, now_us)) return;
    recovery->awaiting_sample = false;
    if (recovery->attempts >= IMU_RECOVERY_MAX_ATTEMPTS) {
        recovery->state = IMU_RECOVERY_FAULT;
        recovery->retry_at_us = now_us + IMU_FAULT_RETRY_US;
    } else {
        recovery->retry_at_us = now_us + IMU_RECOVERY_DELAY_US;
    }
}

void imu_recovery_sample(imu_recovery_t *recovery, int64_t now_us)
{
    if (!recovery) return;
    recovery->state = IMU_RECOVERY_READY;
    recovery->attempts = 0;
    recovery->retry_at_us = 0;
    recovery->last_sample_us = now_us;
    recovery->awaiting_sample = false;
}

bool imu_recovery_stalled(const imu_recovery_t *recovery, int64_t now_us)
{
    if (!recovery || now_us < recovery->last_sample_us) return false;
    return now_us - recovery->last_sample_us >= IMU_STALL_TIMEOUT_US;
}

bool imu_recovery_due(const imu_recovery_t *recovery, int64_t now_us)
{
    if (!recovery || recovery->awaiting_sample) return false;
    if (recovery->state == IMU_RECOVERY_FAULT || recovery->state == IMU_RECOVERY_WAITING)
        return now_us >= recovery->retry_at_us;
    return recovery->state == IMU_RECOVERY_READY;
}