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
    parser.add_argument('--source', type=Path, default=Path('D:/Espressif/measurements/log.neckmonitor_imu_bringup.20261108110524.txt'))
    parser.add_argument('--output-prefix', type=Path, default=Path('D:/Espressif/measurements/posture_test_20261108'))
    parser.add_argument('--no-plots', action='store_true', help='Skip matplotlib and PNG generation')
    args = parser.parse_args(argv)
    source, prefix = args.source, args.output_prefix
    if source.resolve() == prefix.with_suffix('.csv').resolve():
        parser.error('Output CSV must not overwrite the source')
    prefix.parent.mkdir(parents=True, exist_ok=True)
    os.environ['MPLCONFIGDIR'] = 'D:/Espressif/cache/matplotlib'
    import numpy as np
    log = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', source.read_text(encoding='utf-8',errors='replace'))
    header = next(line for line in log.splitlines() if line.startswith('uptime_us,'))
    rows = [line.split(',') for line in log.splitlines()
            if re.match(r'^\d+,', line) and len(line.split(',')) == 18]
    if len(rows) < 2:
        raise ValueError('Expected at least two 18-column samples')
    a = np.asarray(rows, dtype=float)
    t = (a[:,0] - a[0,0])/1e6
    valid = a[:,8] == 1
    dt = np.diff(a[:,0])
    acc = a[:,1:4] * .000061
    ap = np.degrees(np.arctan2(-acc[:,0], np.hypot(acc[:,1],acc[:,2])))
    ar = np.degrees(np.arctan2(acc[:,1],acc[:,2]))
    if not valid.any():
        raise ValueError('No valid calibrated angle samples')
    first_valid = np.flatnonzero(valid)[0]
    zero = a[first_valid,9:11] - a[first_valid,11:13]
    acc_relative = np.column_stack([ap-zero[0], ar-zero[1]])

    def window(lo, hi):
        m = (t >= lo) & (t < hi) & valid
        if not m.any():
            raise ValueError(f'No valid samples in selected window {lo}..{hi} s')
        return dict(start_s=float(lo), end_s=float(hi), samples=int(m.sum()),
                    relative_mean_deg=a[m,11:13].mean(0).tolist(),
                    relative_std_deg=a[m,11:13].std(0).tolist(),
                    gravity_relative_mean_deg=acc_relative[m].mean(0).tolist(),
                    corrected_gyro_mean_dps=a[m,13:16].mean(0).tolist(),
                    corrected_gyro_std_dps=a[m,13:16].std(0).tolist())

    initial = window(40,50)
    last = window(t[-1]-10,t[-1]+.001)
    gaps = np.flatnonzero(dt > 75000)
    errors = [line for line in log.splitlines() if re.search(r'\bE \(|failed|panic',line,re.I)]
    stats = dict(source=str(source), samples=len(a), duration_s=float(t[-1]),
                 user_confirmed_setup=('Returned approximately; position and angle were not fixed.' if source.name == 'log.neckmonitor_imu_bringup.20261108110524.txt' else 'Not supplied for this input; selected windows require independent review.'),
                 mean_output_hz=float((len(a)-1)/t[-1]), valid_angle_samples=int(valid.sum()),
                 calibration_messages=[l for l in log.splitlines() if 'CALIBRATION OK' in l],
                 first_valid_time_s=float(t[first_valid]),
                 bench_zero_sensor_deg=zero.tolist(),
                 interval_us=dict(min=int(dt.min()),max=int(dt.max())),
                 gaps_over_75ms=[dict(at_s=float(t[i]),interval_us=int(dt[i])) for i in gaps],
                 nonpositive_intervals=int((dt <= 0).sum()), logged_errors=errors,
                 relative_min_deg=np.nanmin(a[valid,11:13],axis=0).tolist(),
                 relative_max_deg=np.nanmax(a[valid,11:13],axis=0).tolist(),
                 initial_stationary_window=initial, final_10_seconds=last,
                 disposition='Offline statistics only. Historical fixed-reference return test remains deferred; no known-angle accuracy accepted.',
                 limits=['No external angle reference or fixed fixture documented.',
                         'Initial pose is a bench zero, not a neck neutral pose.',
                         'Acceleration-based agreement does not exclude bias, mounting movement, or external acceleration.',
                         'One long output interval does not identify its cause or quantify internal sensor data loss.'])
    with prefix.with_suffix('.csv').open('w', newline='',encoding='utf-8') as f:
        writer=csv.writer(f); writer.writerow(header.split(',')); writer.writerows(rows)
    prefix.with_name(prefix.name+'_summary.json').write_text(json.dumps(stats,indent=2,ensure_ascii=False),encoding='utf-8')

    if not args.no_plots:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig, axes = plt.subplots(3,1,figsize=(12,9),layout='constrained')
        for i,label in enumerate(['Pitch','Roll']):
            axes[0].plot(t[valid],a[valid,11+i],lw=.8,label=label)
            m=valid & (t >= t[-1]-30)
            axes[2].plot(t[m],a[m,11+i],lw=1,label=label+' fused')
            axes[2].plot(t[m],acc_relative[m,i],lw=.6,ls='--',alpha=.75,label=label+' gravity only')
        for i,label in enumerate(['X','Y','Z']): axes[1].plot(t[valid],a[valid,13+i],lw=.6,label=label)
        axes[0].axvspan(0,t[first_valid],color='gray',alpha=.15,label='Calibrating')
        axes[0].axvspan(40,50,color='green',alpha=.12)
        axes[0].axvspan(t[-1]-10,t[-1],color='orange',alpha=.12)
        axes[0].set_ylabel('Relative tilt (deg)')
        axes[1].set_ylabel('Corrected angular rate (deg/s)')
        axes[2].set_ylabel('Final 30 s: tilt (deg)')
        for ax in axes:
            ax.grid(alpha=.25);ax.legend(loc='upper right',ncols=2);ax.set_xlabel('Seconds since first captured sample')
        fig.suptitle('Calibrated breadboard IMU test - 2026-11-08\nTilt response verified; return repeatability deferred (no fixed fixture)')
        fig.savefig(prefix.with_name(prefix.name+'_plot.png'),dpi=150)
        plt.close(fig)

    report=f'''# 新版固件姿态角实物检验 · 2026-11-08

    以下是离线输出统计，不单独证明烧录成功、回零或角度精度。脚本沿用历史 40～50 秒静置选窗；更换输入时须先确认该时间段。历史固定参考回零检验按用户要求暂缓。

    - 样本 {len(a)} 条，覆盖 {t[-1]:.3f} 秒，平均输出 {stats['mean_output_hz']:.5f} Hz；其中角度有效 {valid.sum()} 条。
    - 日志有 {len(stats['calibration_messages'])} 次 `CALIBRATION OK`，首次有效角度在记录后 {t[first_valid]:.3f} 秒。
    - 输出间隔 {dt.min()/1000:.3f}～{dt.max()/1000:.3f} ms；超过 75 ms 的间隔 {len(gaps)} 个，详见 JSON。匹配错误行 {len(errors)} 条；非递增时间戳 {stats['nonpositive_intervals']} 个。
    - 相对俯仰范围 {stats['relative_min_deg'][0]:.3f}～{stats['relative_max_deg'][0]:.3f}°，横滚 {stats['relative_min_deg'][1]:.3f}～{stats['relative_max_deg'][1]:.3f}°；无外部角度基准，仅证明响应。
    - 初始参考方向为传感器俯仰 {zero[0]:.3f}°、横滚 {zero[1]:.3f}°；相对零点不是传感器绝对水平，也不是颈部中立位。
    - 40～50 秒静置段相对角均值：{initial['relative_mean_deg'][0]:.4f}° / {initial['relative_mean_deg'][1]:.4f}°；标准差：{initial['relative_std_deg'][0]:.4f}° / {initial['relative_std_deg'][1]:.4f}°。
    - 最后 10 秒相对角均值：{last['relative_mean_deg'][0]:.4f}° / {last['relative_mean_deg'][1]:.4f}°；标准差：{last['relative_std_deg'][0]:.4f}° / {last['relative_std_deg'][1]:.4f}°。
    - 最后 10 秒纯加速度方向相对角均值：{last['gravity_relative_mean_deg'][0]:.4f}° / {last['gravity_relative_mean_deg'][1]:.4f}°；与融合角方向变化相近，因此不能仅根据残余相对角判定陀螺积分漂移。尚不能排除放置差异、器件偏置或外部加速度。

    输入摆放说明：{stats['user_confirmed_setup']}。没有固定参考时，残余角不能作为固件回零误差。

    建议将 IMU 轻贴固定到硬质平板，并在桌面标记初始位置和方向；重新校准后，连同平板一起缓慢倾斜，再回到同一参考位置检验。历史记录使用约 2° 作为排查参考，此值不是角度精度验收标准。

    原始日志：`{source}`。
    数据：`{prefix.with_suffix('.csv')}`。
    统计：`{prefix.with_name(prefix.name+'_summary.json')}`。
    曲线：`{prefix.with_name(prefix.name+'_plot.png')}`。
    '''
    prefix.with_name(prefix.name+'_analysis.md').write_text(report,encoding='utf-8')
    print(json.dumps(stats,ensure_ascii=False,indent=2))

    return 0


if __name__ == '__main__':
    raise SystemExit(main())
