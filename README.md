<div align="center">

# 颈护 · NeckMonitor

**从一次低头到一份姿态日报**

挂脖式姿态监测终端 · 华为云 IoTDA · 个人与群体看板

[快速体验](#快速体验) · [工作原理](#工作原理) · [开发与验证](#开发与验证) · [项目导航](#项目导航)

</div>

NeckMonitor 帮助长时间伏案的人回答三个问题：今天低头了多久？哪个时段最集中？近两周的习惯有没有变化？

挂脖终端以佩戴者的自然平视姿态为参考，在设备上识别前倾并累计时长。云端将每次佩戴记录汇总成小时分布和每日趋势，用户可以回看具体时段，再决定何时调整屏幕位置或起身活动。

![颈护个人看板：监测时长、低头占比、小时分布和近 14 天趋势](云端/展示/dashboard.png)

*图为本机合成数据。示例当天共佩戴 7 次，低头时间占监测时长的 25.8%，其中 10:00–11:00 最集中。右侧虚线表示个人历史基线。*

> 第十一届华为 ICT 大赛 · 创新赛赛题一。项目处于原型联调阶段，姿态分档用于日常习惯观察，不用于医学诊断。

## 快速体验

**无需硬件、华为云账号或模型密钥。** 本地预览会生成合成事件，启动独立的 SQLite 数据库和模拟分析服务。截图使用多次佩戴的演示数据，默认样例的数值会有所不同。

在 Windows 上准备 Git、Python 3.13 和 Node.js 22 或 24。需要该私有仓库的读取权限。已在试用分支根目录时，直接从第二步开始。

**1. 获取独立试用版**

```powershell
git clone --single-branch --branch codex/acceptance-1215 https://github.com/Jayceh77x/NeckMonitor-v2.git NeckMonitor-acceptance
Set-Location NeckMonitor-acceptance
```

**2. 安装依赖并启动**

```powershell
py -3.13 -m venv 云端\.venv
.\云端\.venv\Scripts\python.exe -m pip install -r 云端\requirements.txt
Set-Location 前端\11.5
npm.cmd ci
Remove-Item Env:NECKMON_AI_SOURCE -ErrorAction SilentlyContinue
.\Open-AI-Preview.cmd
```

打开 **[http://127.0.0.1:5175/](http://127.0.0.1:5175/)**，确认顶部显示「本机合成联调数据」。

- 在**个人视图**选中趋势图上的一天，核对当天的监测秒数、低头秒数和占比。
- 在**姿态分析与建议**中查看会话摘要，区分有上报证据的区间和缺少连续记录的区间。
- 切到**群体视图**查看所选日期的设备汇总。默认样例只有一台设备 `sim-001`。

<details>
<summary>再次启动、停止服务与常见问题</summary>

- 再次体验时，在仓库根目录运行 `前端\11.5\Open-AI-Preview.cmd` 即可。若本机设置过 `NECKMON_AI_SOURCE`，先在当前 PowerShell 清除此环境变量，避免切换到已有数据源。
- 预览使用 `5175`（前端）和 `8803`（本地分析服务）。退出时在两个窗口分别按 `Ctrl+C`。端口被占用时先确认原服务用途。
- 页面加载失败时，先确认后端窗口没有报错，再检查 `云端\.venv` 和 `前端\11.5\node_modules` 是否安装完整。预览数据保存在本机 `_tmp/`。
- 若要读取已授权的 SQLite 快照或导入 CSV，见[本机 AI 分析预览](云端/README.md#本机-ai-分析预览)。

</details>

## 工作原理

```mermaid
flowchart LR
    A["挂脖终端<br/>ESP32-C3 + 六轴 IMU"] -->|"姿态事件 · MQTT/TLS"| B["华为云 IoTDA"]
    B -->|"规则转发"| C["ECS · FastAPI"]
    C --> D[("MySQL<br/>事件与建议")]
    C --> E[("Redis<br/>在线与会话状态")]
    C -->|"REST API"| F["Vue 3 + ECharts<br/>个人与群体看板"]
    D -.->|"授权快照"| G["可选分析服务<br/>规则 / DeepSeek"]
    G -.->|"窗口摘要与建议"| F
```

### 设备如何判断低头

XIAO ESP32-C3 以 20 Hz 采集 LSM6DS3TRC 的加速度和角速度。开机时先在桌面静止校准，佩戴后再用稳定的平视窗口建立个人参考。固件对最近 21 帧取中位数，姿态变化持续约 2 秒才确认切换。

| 状态 | 当前原型的判定 | 计时方式 |
| --- | --- | --- |
| 正常 | 平视参考附近 | 计入佩戴时段 |
| 轻度低头 | 相对前倾达到 15° | 累计低头秒数 |
| 重度低头 | 相对前倾达到 35° | 累计低头秒数 |
| 摘下 | 确认结束佩戴 | 结算余量，关闭会话 |

回落时使用 13° 和 33° 两个较低阈值，减少临界角度附近的反复切换。安装方向、设备滑动和手持都会影响结果。以上角度是原型的实验参数。

### 一条记录如何变成日报

日常上报发送姿态类别、角度和**自上次上报以来新增的低头秒数**。持续低头时每累计 60 秒上报一次，姿态切换时结算剩余整秒。原始六轴采样保留在本地，另有 BLE 采集工具用于离线复核。

例如，一次佩戴从 09:00 持续到 09:10，期间两次上报分别新增 60 秒和 30 秒低头时间。日报记录的监测时长为 600 秒，低头时长为 90 秒，低头占比为 **15%**。同一设备、同一时间戳的重复上报只计一次。

| 指标 | 计算与解读 |
| --- | --- |
| 监测时长 | 按会话首末事件估算，短会话按至少 60 秒计，再按北京时间切分。仅有摘下标记的会话不计入。 |
| 低头时长 | 汇总轻度、重度低头事件的增量，每条最多计 60 秒，归入上报时间所在的小时。 |
| 低头占比 | 低头时长除以监测时长。若低头增量超出监测覆盖，界面保留原始秒数并提示不可比。 |
| 相邻上报覆盖 | 分析服务只累计同一会话中相邻有效佩戴点间隔不超过 120 秒的部分。它可能短于日报监测时长。 |

**可靠性。** 设备在本地保留待发送事件，收到 MQTT 确认后出队。云端用数据库唯一约束去重，写库失败时尝试本地持久化并重放。未校时的 IoTDA 上报单独保存到 `.unsynced` 文件，留待核对，避免错误时间戳拉长会话。

**分析与隐私。** 姿态分类和时长统计均可独立运行。启用 DeepSeek 时，服务只发送去标识的窗口摘要，模型从预设建议中选择。模型不可用或额度耗尽时回退到规则建议。不要在 `VITE_*`、截图或日志中放入设备密钥、数据库密码或模型密钥。

## 开发与验证

本分支已整合固件、云端和前端，**无需另行应用补丁**。本机预览用于查看看板和分析结果。验证事件接收、落库和去重时，请使用下面的核心 API 或回归测试。

<details>
<summary><strong>本地 API 实验</strong> · 发送一条记录，验证去重和日报</summary>

在新克隆的仓库根目录完成 Python 依赖安装后，打开两个 PowerShell 窗口。窗口 A 启动仅监听本机的开发服务。使用单独的数据库与补传文件，不复制生产配置。

```powershell
Set-Location 云端
$env:ENV = 'dev'
$env:DATABASE_URL = 'sqlite:///./readme-demo.db'
$env:EVENT_SPOOL_PATH = './queue_events.jsonl.readme'
$env:REDIS_URL = 'redis://127.0.0.1:1/0'
$env:POSTURE_AI_MODE = 'off'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8081
```

窗口 B 用开发补录接口连续提交两次相同记录。这里特意不使用 Redis，验证数据库去重。

```powershell
$api = 'http://127.0.0.1:8081/api/v1'
$body = @{
  device_id = 'readme-demo'
  session_id = 'a1b2c3d4e5f6'
  ts = 1793629800
  posture_class = 1
  bad_duration_s = 15
  pitch = 2000
  roll = 0
  motion_var = 12
  battery = 85
  fw_ver = '0.4.3'
  trigger = 2
} | ConvertTo-Json
1..2 | ForEach-Object {
  (Invoke-RestMethod -Method Post -Uri "$api/events" -ContentType 'application/json' -Body $body).data
}
(Invoke-RestMethod "$api/report/daily?device_id=readme-demo&date=2026-11-02").data |
  Select-Object event_count, total_s, bad_s, bad_ratio
```

空库首次运行时，第二次请求应返回 `deduped=true`。日报应显示 **1 条事件、监测 60 秒、低头 15 秒、占比 0.25**。更多接口见[本机 Swagger](http://127.0.0.1:8081/docs)。结束后在窗口 A 按 `Ctrl+C`。

</details>

<details>
<summary><strong>自动化回归</strong> · 云端、离线评估与前端</summary>

从仓库根目录运行。使用全新测试环境，不复制生产 `.env`，不加 `--real`。

```powershell
Set-Location 云端
$env:PYTHONUTF8 = '1'
$env:ENV = 'dev'
$env:DATABASE_URL = 'sqlite:///./sandbox.db'
$env:REDIS_URL = 'redis://127.0.0.1:1/0'
$env:POSTURE_AI_MODE = 'off'
.\.venv\Scripts\python.exe -m unittest discover
.\.venv\Scripts\python.exe smoke_test.py
.\.venv\Scripts\python.exe contract_test.py
.\.venv\Scripts\python.exe -m unittest discover -s 姿态离线评估
Set-Location ..\前端\11.5
npm.cmd test
npm.cmd run build
```

`d1a1a51` 的离线回归通过了 81 项云端单元测试、34 项冒烟检查、150 项契约检查、21 项离线评估测试和 36 项前端测试。固件通过 6 组主机 C 测试的普通及 NDEBUG 构建，以及 33 项 Python 测试，其中串口使用替身。

</details>

<details>
<summary><strong>真机联调</strong> · 从设备上报核对到看板</summary>

1. 按[接线与构建指南](固件/imu_bringup/README.md)准备板卡和 2.4 GHz Wi-Fi。自动佩戴需要[无线采集版](固件/imu_bringup/无线采集.md)，启用 `-DNECKMONITOR_CAPTURE=ON` 和 `BENCH_REPORT_ENABLED=1`。
2. 开机后平放静止约 30 秒，等到 `CALIBRATION OK` 和 `WINDOW READY`。按固定方向佩戴并自然平视约 10 秒，观察 `WEAR START`。
3. 测试平视、低头、恢复、摘下及重戴。记录脱敏后的 `device_id`、`ts`、`session_id` 和 `fw_ver`，用同一条事件核对串口、IoTDA 转发、数据库、日报和看板。MQTT 的 PUBACK 只表示消息代理已确认接收。
4. 用测试设备验证断网补传和断电恢复。正常写入时，检查点之间最多可能损失约 15 秒加一次调度间隔。持续写入失败时无法保证该上界。

反馈问题请附 `git rev-parse --short HEAD`、运行环境、数据来源、复现步骤、期望与实际结果以及脱敏日志。

</details>

**验收边界** · 当前候选版仍需完成 ESP-IDF 目标构建、真机长稳与功耗测试、实际 MySQL / Redis 迁移及 HTTPS 回调联调。数据库与本地补传同时失败、永久 SQL 错误隔离、快速重戴总结和历史异常数据处理仍有待验证或完善。

## 项目导航

| 想了解什么 | 入口 |
| --- | --- |
| 硬件、固件和无线采集 | [硬件交付](固件/硬件交付/README.md) · [ESP-IDF 工程](固件/imu_bringup/) · [BLE 采集](固件/imu_bringup/无线采集.md) |
| 云端服务和分析算法 | [云端指南](云端/README.md) · [统计与分析源码](云端/app/services/) · [姿态离线评估](云端/姿态离线评估/README.md) |
| 看板与部署 | [Vue 应用](前端/11.5/) · [ECS 部署](云端/deploy/README.md) · [受保护看板](云端/deploy/private-dashboard.md) |
| 设计与协作 | [执行方案](文档/华为ICT创新赛_执行方案.md) · [接口契约 v1.4.2](文档/华为ICT创新赛_接口契约.md) · [协作约定](AGENTS.md) |

接口字段与签名以冻结契约为准。变更前请同步固件、云端和前端负责人，并更新契约第 8 节。
