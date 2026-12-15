#include <stdio.h>
#include "test_check.h"
#include "imu_recovery.h"

int main(void)
{
    imu_recovery_t recovery;
    imu_recovery_init(&recovery, 0);
    assert(recovery.state == IMU_RECOVERY_READY);
    assert(imu_recovery_due(&recovery, 0));

    imu_recovery_fail(&recovery, 0);
    assert(recovery.state == IMU_RECOVERY_WAITING);
    assert(!imu_recovery_due(&recovery, 999999));
    assert(imu_recovery_due(&recovery, 1000000));
    for (unsigned i = 1; i < IMU_RECOVERY_MAX_ATTEMPTS; ++i)
        imu_recovery_fail(&recovery, i * INT64_C(1000000));
    assert(recovery.state == IMU_RECOVERY_FAULT);
    assert(!imu_recovery_due(&recovery, 100000000));

    imu_recovery_init(&recovery, 2000000);
    assert(!imu_recovery_stalled(&recovery, 4999999));
    assert(imu_recovery_stalled(&recovery, 5000000));
    assert(imu_recovery_due(&recovery, 5000000));
    imu_recovery_sample(&recovery, 5000000);
    assert(recovery.state == IMU_RECOVERY_READY);
    assert(!imu_recovery_stalled(&recovery, 7999999));
    assert(imu_recovery_stalled(&recovery, 8000000));

    /* Repeated successful register initialization is not recovery until a
     * real sample arrives. Persistent STATUS stall must still reach FAULT. */
    imu_recovery_init(&recovery, 0);
    int64_t now_us = IMU_STALL_TIMEOUT_US;
    for (unsigned i = 0; i < IMU_RECOVERY_MAX_ATTEMPTS; ++i) {
        assert(imu_recovery_stalled(&recovery, now_us));
        imu_recovery_fail(&recovery, now_us);
        imu_recovery_restarted(&recovery, now_us);
        now_us += IMU_STALL_TIMEOUT_US;
    }
    assert(recovery.state == IMU_RECOVERY_FAULT);
    assert(!imu_recovery_due(&recovery, now_us));

    /* Four failures followed by a successful fifth init must permit a real
     * sample to clear all recovery state. */
    imu_recovery_init(&recovery, 0);
    for (unsigned i = 0; i < IMU_RECOVERY_MAX_ATTEMPTS - 1; ++i)
        imu_recovery_fail(&recovery, i * INT64_C(1000000));
    imu_recovery_restarted(&recovery, 4000000);
    assert(recovery.awaiting_sample);
    imu_recovery_sample(&recovery, 4100000);
    assert(recovery.state == IMU_RECOVERY_READY && !recovery.attempts);

    /* Reaching the limit is a persistent but recoverable state. */
    imu_recovery_init(&recovery, 0);
    for (unsigned i = 0; i < IMU_RECOVERY_MAX_ATTEMPTS; ++i)
        imu_recovery_fail(&recovery, i * INT64_C(1000000));
    int64_t low_retry_us = recovery.retry_at_us;
    assert(low_retry_us > 100000000);
    assert(!imu_recovery_due(&recovery, 100000000));
    assert(imu_recovery_due(&recovery, low_retry_us));
    imu_recovery_restarted(&recovery, low_retry_us);
    assert(recovery.awaiting_sample);
    imu_recovery_sample(&recovery, low_retry_us + 100000);
    assert(recovery.state == IMU_RECOVERY_READY && !recovery.attempts);
    puts("PASS: bounded IMU retry, delay, stall recovery and persistent fault");
    return 0;
}