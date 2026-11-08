"""Offline historical breadboard analysis; imports never read files or open hardware.

Defaults reproduce the 2026-11-08 selected windows. New input requires review
of those windows; statistics are not a known-angle or return-repeatability test.
All generated output and matplotlib cache default to drive D.
"""
import argparse
import csv
import json
import os
from pathlib import Path
import re


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path('D:/Espressif/measurements/log.neckmonitor_imu_bringup.20261108095754.txt'))
    parser.add_argument('--output-prefix', type=Path, default=Path('D:/Espressif/measurements/imu_tilt_test_20261108'))
    parser.add_argument('--no-plots', action='store_true', help='Skip matplotlib and PNG generation')
    args = parser.parse_args(argv)
    source, prefix = args.source, args.output_prefix
    if source.resolve() == prefix.with_suffix('.csv').resolve():
        parser.error('Output CSV must not overwrite the source')
    prefix.parent.mkdir(parents=True, exist_ok=True)
    os.environ['MPLCONFIGDIR'] = 'D:/Espressif/cache/matplotlib'
    import numpy as np
    log = source.read_text(encoding='utf-8', errors='replace')
    log = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', log)
    rows = [list(map(int, s.strip().split(','))) for s in log.splitlines()
            if re.fullmatch(r'\d+(?:,-?\d+){6}', s.strip())]
    a = np.asarray(rows, dtype=np.int64)
    if len(a) < 2:
        raise ValueError('Expected at least two 7-column raw samples')
    t = (a[:, 0] - a[0, 0]) / 1e6
    dt = np.diff(a[:, 0])
    acc = a[:, 1:4] * 0.000061
    gyro = a[:, 4:7] * 0.00875
    pitch = np.degrees(np.arctan2(-acc[:, 0], np.hypot(acc[:, 1], acc[:, 2])))
    roll = np.degrees(np.arctan2(acc[:, 1], acc[:, 2]))

    def describe_window(start, end):
        m = (t >= start) & (t < end)
        if not m.any():
            raise ValueError(f'No samples in historical selected window {start}..{end} s')
        return dict(start_s=start, end_s=end, samples=int(m.sum()),
                    acc_mean_g=acc[m].mean(axis=0).tolist(),
                    acc_std_g=acc[m].std(axis=0).tolist(),
                    acc_norm_mean_g=float(np.linalg.norm(acc[m], axis=1).mean()),
                    gyro_mean_dps=gyro[m].mean(axis=0).tolist(),
                    gyro_std_dps=gyro[m].std(axis=0).tolist(),
                    pitch_mean_deg=float(pitch[m].mean()), pitch_std_deg=float(pitch[m].std()),
                    roll_mean_deg=float(roll[m].mean()), roll_std_deg=float(roll[m].std()))

    static = describe_window(180, 210)
    before = describe_window(110, 120)
    bias = np.asarray(static['gyro_mean_dps'])
    errors = re.findall(r'^.*(?:Read failed|Sensor initialization failed|No device at|\bE \(\d+\)).*$', log, re.M)
    stats = dict(source=str(source), samples=len(rows), duration_s=float(t[-1]),
                 output_hz=float((len(a)-1)/t[-1]),
                 interval_us=dict(min=int(dt.min()), max=int(dt.max()), mean=float(dt.mean())),
                 gaps_over_75ms=int((dt > 75000).sum()), nonpositive_intervals=int((dt <= 0).sum()),
                 logged_error_lines=errors,
                 gravity_pitch_range_deg=[float(pitch.min()), float(pitch.max())],
                 gravity_roll_range_deg=[float(roll.min()), float(roll.max())],
                 static_window=static, earlier_rest_window=before,
                 rest_difference_deg=[static['pitch_mean_deg']-before['pitch_mean_deg'],
                                      static['roll_mean_deg']-before['roll_mean_deg']],
                 first_30s=describe_window(0, 30),
                 maximum_absolute_raw_per_axis=np.abs(a[:, 1:]).max(axis=0).tolist(),
                 limits=['First 30 seconds contain motion; do not use as a stationary calibration.',
                         '180-210 seconds was selected offline as an apparently stationary window.',
                         'Angles are gravity-based sensor angles, not calibrated neck angles.',
                         'No known reference angles, wear calibration, or long-duration test.',
                         'CSV times are device uptime, not Unix time; output gaps do not measure internal 104 Hz sensor loss.'])
    with prefix.with_suffix('.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['uptime_us','ax_raw','ay_raw','az_raw','gx_raw','gy_raw','gz_raw'])
        writer.writerows(rows)
    prefix.with_name(prefix.name + '_summary.json').write_text(json.dumps(stats, indent=2, ensure_ascii=False), encoding='utf-8')

    if not args.no_plots:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig, axes = plt.subplots(3, 1, figsize=(12, 8), sharex=True, layout='constrained')
        for i, label in enumerate(['X','Y','Z']):
            axes[0].plot(t, acc[:, i], lw=.7, label=label)
            axes[1].plot(t, gyro[:, i], lw=.7, label=label)
        axes[2].plot(t, pitch, lw=.8, label='Gravity pitch')
        axes[2].plot(t, roll, lw=.8, label='Gravity roll')
        for ax, ylabel in zip(axes, ['Acceleration (g)', 'Angular rate (deg/s)', 'Sensor tilt (deg)']):
            ax.set_ylabel(ylabel)
            ax.axvspan(180, 210, color='green', alpha=.12)
            ax.grid(alpha=.25)
            ax.legend(loc='upper right', ncols=3)
        axes[2].set_xlabel('Seconds since first captured sample')
        fig.suptitle('Breadboard IMU test - 2026-11-08 | 20 Hz | green: selected stationary window\nUncalibrated sensor angles; moving acceleration affects tilt estimates')
        fig.savefig(prefix.with_name(prefix.name + '_plot.png'), dpi=160)
        plt.close(fig)

    report = f'''# 面包板 IMU 自由倾斜检验（2026-11-08）

    以下为历史 7 列原始数据的离线统计，沿用 110～120 秒及 180～210 秒选窗。更换输入时须确认这些窗口的实际动作；统计结果不单独构成角度精度、回平或长期稳定性验收。

    - 记录：{len(a)} 条样本，{t[-1]:.3f} 秒，输出 {stats['output_hz']:.5f} Hz。
    - 相邻时间戳间隔：{dt.min()/1000:.3f}～{dt.max()/1000:.3f} ms；超过 75 ms 的间隔 {stats['gaps_over_75ms']} 个；非递增时间戳 {stats['nonpositive_intervals']} 个。
    - 日志错误行：{len(errors)}。这是输出节拍检查，不能据此断言传感器内部 104 Hz 数据无丢失。
    - 重力估算俯仰范围：{pitch.min():.2f}～{pitch.max():.2f}°；横滚范围：{roll.min():.2f}～{roll.max():.2f}°。运动加速度会影响瞬时估角，不能作为已知角度标定结果。
    - 180～210 秒为事后选取的近似静止段，包含 {static['samples']} 个样本；首 30 秒有明显动作，不用作零偏校准。
    - 该静止段重力模长均值：{static['acc_norm_mean_g']:.5f} g；俯仰/横滚标准差：{static['pitch_std_deg']:.4f}° / {static['roll_std_deg']:.4f}°。
    - 陀螺零偏候选值（X/Y/Z，°/s）：{', '.join(f'{v:.5f}' for v in bias)}；轴标准差：{', '.join(f'{v:.5f}' for v in static['gyro_std_dps'])}。仅用于本次离线评估，未写入固件。
    - 110～120 秒与 180～210 秒的静置均值差（俯仰/横滚）：{stats['rest_difference_deg'][0]:.4f}° / {stats['rest_difference_deg'][1]:.4f}°；表示本次回平接近原位，不是重复性精度认证。

    数据换算：加速度 raw × 0.000061 g；角速度 raw × 0.00875 °/s。俯仰 = atan2(-ax, sqrt(ay²+az²))，横滚 = atan2(ay, az)，单位转为度。时间使用设备开机微秒，与契约 Unix 时间不同。

    原始日志：`{source}`。
    CSV：`{prefix.with_suffix('.csv')}`。
    统计：`{prefix.with_name(prefix.name + '_summary.json')}`。
    图：`{prefix.with_name(prefix.name + '_plot.png')}`。

    下一步：实现静止检测与陀螺零偏校准，再输出稳定的传感器姿态角；颈后安装方向固定后设置佩戴中立位，随后接入冻结的数据契约及云端链路。
    '''
    prefix.with_name(prefix.name + '_analysis.md').write_text(report, encoding='utf-8')
    print(json.dumps(stats, ensure_ascii=False, indent=2))

    return 0


if __name__ == '__main__':
    raise SystemExit(main())
