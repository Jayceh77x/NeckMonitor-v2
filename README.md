# NeckMonitor-v2

第十一届华为 ICT 大赛 · 创新赛赛题一 · **颈椎负荷风险评估系统**。挂脖终端通过 Wi-Fi 将姿态事件上传到华为云 IoTDA，ECS 上的 FastAPI 接收并统计，Vue 看板显示日报、趋势、建议与群体排行。

## 12 月 15 日全量审查修复 · 队友试用

分支 `codex/acceptance-1215` 基于 `4dbe99a`，已整合云端、前端和固件候选。无需再打补丁。请在独立目录试用，先不要合并 main、部署到 ECS 或直接覆盖真机固件。

### Windows 本机联调

准备 Git、Python 3.13 和 Node.js 22 或 24。在 PowerShell 执行以下命令。已在本分支仓库根目录时跳过前两行。

```powershell
git clone --single-branch --branch codex/acceptance-1215 https://github.com/Jayceh77x/NeckMonitor-v2.git NeckMonitor-acceptance
Set-Location NeckMonitor-acceptance
py -3.13 -m venv 云端\.venv
.\云端\.venv\Scripts\python.exe -m pip install -r 云端\requirements.txt
Set-Location 前端\11.5
npm.cmd ci
npm.cmd test
npm.cmd run build
Remove-Item Env:NECKMON_AI_SOURCE -ErrorAction SilentlyContinue
.\Open-AI-Preview.cmd
```

浏览器打开 <http://127.0.0.1:5175/>。页面应标明本机合成联调数据。确认个人页有监测和低头时长、小时分布与趋势图，切到群体页再切回，刷新后应正常显示。在手机宽度下确认图表可见且无需横向滚动。此模式使用 8803 端口的本机服务与模拟分析，不需要设备、云端密码或模型密钥。结束时在前后端两个窗口分别按 Ctrl+C。

### 云端回归

另开 PowerShell，从仓库根目录执行。使用全新克隆，不复制生产 .env、不加 --real。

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
```

### 审查结果与验收边界

| 相关 ISSUE | 重点复核 |
| --- | --- |
| 002–004、006、008–012、016–020、022–023、026–027 | 去重、持久兜底、乱序、跨日统计、测试隔离、生产授权与迁移。未校时上报单独存为 .unsynced 待对账，历史坏数据未迁移。异常分母仍保留兼容字段，不据此判断健康风险。 |
| 013、021、028、032–033、039–041 | 看板设备归属、时间展示、图表恢复与分析缓存。补齐窗口边界后须更新覆盖秒数，模式切换不得沿用模拟结果。 |
| 024、036–038 | 离线对照、BLE 无效角与归档质量。测试替身不能证明真实采集质量。 |
| 001、005、007、014–015、025、029–031、034–035 | 固件先按固件目录指南用独立构建目录验证 ESP-IDF。获准使用测试板后依次检查佩戴、低头、摘下、重戴、断网、重启和补传。对照串口、IoTDA、数据库和页面，确认无重复计时、无断电时段虚增。正常检查点允许损失约 15 秒加调度延迟，持续写入失败时不保证。 |

仍需验证真实 MySQL/Redis、HTTPS 回调、迁移回滚、板端持久存储和功耗。双重存储失败应答、永久 SQL 错误隔离、快速重戴总结及冻结契约变更仍待确认。不要执行 eFuse 烧写或生产密钥变更。

反馈时附 `git rev-parse --short HEAD`、环境、复现步骤、预期与实际结果和脱敏日志。请标明使用合成数据还是真机。

## 三个入口

| 要做什么 | 从哪里开始 |
| --- | --- |
| 第一次跑项目，想看数据怎么进、怎么出 | [无设备本地教程](#无设备也能跑的本地后端与前端) · [真机联调](#真机联调) |
| 查系统设计、团队分工和比赛进度 | [执行方案](文档/华为ICT创新赛_执行方案.md)，近期计划看第 6 节 |
| 查 MQTT、REST、数据库和 Redis 的字段 | [冻结接口契约 v1.4.2](文档/华为ICT创新赛_接口契约.md) |

## 真机联调

当前主干里的面包板工程是 `固件/imu_bringup`，适用于 XIAO ESP32-C3 + LSM6DS3TRC。USB 数据线用于供电、烧录和串口调试。无线数据路径是 **2.4 GHz Wi-Fi → IoTDA → ECS**，现版固件没有蓝牙配网入口。

### 1. 拿到设备和联调信息

| 需要什么 | 从哪里拿 |
| --- | --- |
| 已装好的测试板、USB 数据线 | 固件负责人。接线有疑问先断电，对照 [接线表](固件/imu_bringup/README.md#接线断电操作) |
| 项目目录或源码包 | 从团队私有仓库获取。仓库网站打不开时，请负责人通过团队已可用的渠道交付对应提交的工作副本。需要使用 D 盘联调工具时，保留 Git 工作区供工具读取跟踪文件 |
| 已烧录版本、Git 提交号、热点名称和密码 | 固件负责人私下交接。用预烧好的板时，热点必须匹配板上已编译的配置 |
| IoTDA 设备 ID、实例专属接入域名 | 云端负责人。本轮使用 `neck-001`，华东-上海一 `NeckMonitor_V2` 实例 |
| IoTDA 原始设备密钥 | **仅重新编译配置时需要**。由负责人私下提供，填写到固件本地 `.env` 的 `IOTDA_DEVICE_SECRET`。Wi-Fi 密码用于连热点，原始设备密钥用于 MQTT 登录 |
| ECS 公网 API 根地址 | 云端负责人提供，格式为 `http://公网IP:8080`，末尾不加 `/api/v1` |
| 控制台操作人 | 本人已有合法访问权限就自行查看。控制台打不开时，把设备 ID 和本次 `ts` 发给能访问的 A，请他查 IoTDA 和 ECS |

真实密码、设备密钥、`.env`、生成头文件和含凭据的固件二进制按私有配置处理。提交、群聊、截图和录屏仅使用脱敏信息。预烧板联调无需华为云账号。

### 2. 打开与固件匹配的热点

**沿用预烧固件**时，可以在另一台支持 2.4 GHz 的手机或电脑上开启**同名、同密码**的热点。板子按烧录进去的 Wi-Fi 配置查找网络。原热点和复现热点选一个开启即可，免得同名网络干扰排查。

1. Windows 按 `Win+I`，点 **网络和 Internet → 移动热点**。
2. 在 **共享我的 Internet 连接来源** 选一条能上网的连接，**共享方式**选 **Wi-Fi**。
3. 在 **属性 → 编辑**，填写交接的网络名称、密码，**网络频带**选 **2.4 GHz**，点 **保存**。手机热点则在 **设置 → 个人热点** 中找 2.4 GHz 或兼容性选项，具体名称随机型而异。
4. 打开 **移动热点** 开关。USB 插上设备后，串口出现 `WIFI CONNECTED` 才算拿到网络地址。地址拿到了但设备无法校时或登录 IoTDA 时，继续查热点的出网能力。[Windows 移动热点说明](https://support.microsoft.com/zh-cn/windows/experience/connectivity-networking/use-your-windows-device-as-a-mobile-hotspot)

**需要改名、改密码，或现有板没打开 bench 同步**时，按下一节重新编译和烧录。

### 3. 换热点或换电脑时重新烧录

1. 如需安装，在 Windows 打开 **ESP-IDF Installation Manager**，安装项目用过的 **ESP-IDF 6.1**。进入 **Manage Installations → Open Dashboard**，选该版本，点 **Open IDF Terminal**，用 PowerShell 终端操作。如果已经按项目布局安在 `D:\Espressif\v6.1\esp-idf`，可以直接双击 `固件\imu_bringup\open_idf.cmd`。在终端运行 `idf.py --version` 确认环境。[ESP-IDF Windows 安装](https://docs.espressif.com/projects/esp-idf/en/stable/esp32c3/get-started/windows-setup.html) · [打开终端、烧录与监视](https://docs.espressif.com/projects/esp-idf/en/stable/esp32c3/get-started/windows-start-project.html)
2. 在资源管理器打开仓库文件夹，点地址栏复制完整路径。在 **ESP-IDF PowerShell** 中执行下列命令，把示例路径换成刚才复制的路径。已经有 `.env` 时命令会保留它。

   ```powershell
   $repo = 'D:\work\NeckMonitor-v2'
   Set-Location -LiteralPath (Join-Path $repo '固件\imu_bringup')
   if (-not (Test-Path -LiteralPath '.env')) {
       Copy-Item -LiteralPath '.env.example' -Destination '.env'
   }
   notepad.exe .env
   ```

3. 在记事本里填好下面各项，再按 `Ctrl+S`。域名和设备 ID 可沿用为本项目准备的模板值，以 A 提供的实际配置为准。

   | 配置 | 填什么 |
   | --- | --- |
   | `WIFI_SSID` / `WIFI_PASSWORD` | 你刚打开的热点名称与密码，大小写和空格一致 |
   | `NTP_SERVER` | 模板已有值，能正常校时时保留 |
   | `IOTDA_HOST` | 该 IoTDA 实例的设备接入域名，只填主机名 |
   | `IOTDA_DEVICE_ID` | 本轮分配给你的设备 ID |
   | `IOTDA_DEVICE_SECRET` | 原始设备密钥。固件校时后自动生成 MQTT 登录签名 |
   | `BENCH_REPORT_ENABLED` | 本轮桌面测试设为 `1`，启用串口 `s` 同步 |

4. 插上 USB 数据线。右键 Windows **开始 → 设备管理器 → 端口 (COM 和 LPT)**，找 Espressif USB Serial/JTAG 对应的 `COMx`。分不清时，拔下再插一次，看哪一项消失后重新出现。如果有串口桥接或其他终端在运行，先关掉它以释放 COM 口。
5. 回到 ESP-IDF PowerShell 执行。把 `COM14` 换成上一步看到的实际端口。构建路径用本机可写的英文路径，目录可按盘符调整。

   ```powershell
   $buildDir = 'D:\Espressif\builds\neckmonitor-imu'
   $port = 'COM14'
   idf.py -B $buildDir build
   idf.py -B $buildDir -p $port flash monitor
   ```

6. 烧录后 monitor 会打开。要退出，按 **Ctrl+]**。如果设备一直进不了烧录流程，先确认 COM 口和数据线，再按住板上的 **BOOT**、按一下 **RESET**、松开 **BOOT**，重试烧录。使用预烧好的板时，可在已有构建目录的 ESP-IDF 终端运行 `idf.py -B $buildDir -p $port monitor`，或使用串口工具打开该 COM 口，波特率 **115200**。

编译初次需要 ESP-IDF 工具链及组件依赖。下载站点受限时，由固件负责人提供团队已有的经验证安装包或预烧板，以及对应的源代码版本。[项目构建与依赖详情](固件/imu_bringup/README.md#编译与烧录)

### 4. 串口触发一条上报

1. 确认热点开启，把板子平放、保持静止再上电或按一次 **RESET**。先等约 **30 秒**完成桌面校准，校准期间别碰模块。
2. 在串口中分别确认下列标志。网络日志与采样日志是并行的，出现顺序可能交错。

   | 标志 | 说明 |
   | --- | --- |
   | `CALIBRATION OK`、`WINDOW READY` | 校准完成，已形成约 5 秒的有效采样窗口 |
   | `WIFI CONNECTED` | 设备已经接入热点并取得 IP |
   | `TIME SYNC OK` | 设备已经校时 |
   | `IOTDA CONNECTED` 或状态里的 `mqtt=1` | MQTT/TLS 登录成功 |

3. 点串口监视器窗口，键入小写 **s**，按 **Enter**。看到 `SYNC REQUESTED` 后继续等。当前 bench 固件手动触发上报，相邻成功发送时隙至少 **60 秒**，重启也不会跳过这个间隔。
4. 找到 `REPORT_JSON`，抄下里面的 **`properties.ts`、`session_id`、`fw_ver`**，再确认有 **`REPORT PUBACK CONFIRMED`**。留一张屏幕截图或一小段日志。PUBACK 证明 MQTT 收到这条消息，后面还要核对云端有没有同一条。

### 5. 用同一笔 ts 验证 IoTDA 和 ECS

1. **IoTDA**。在华为云控制台选择 **华东-上海一 → 设备接入 IoTDA → `NeckMonitor_V2` → 设备 → 所有设备**。点 `neck-001` 的设备名称或 **详情**，在 **设备信息 → 物模型数据** 找 **posture**，对比最新更新时间和 **ts**。若没有匹配，点设备页的 **消息跟踪**，查看本次测试时间段内的属性上报和转发记录。项目已有 **规则 → 数据转发 → `push-to-backend`**，匹配 `neck-001` 的 `posture` 属性，转发到 ECS。
2. **ECS**。新开浏览器标签页，在地址栏输入 **API 根地址 + `/api/v1/device/neck-001/status`**，按回车。按 `Ctrl+F` 搜 `latest_ts`，必须与串口的 `ts` 一致。再核对 `last_seen`、`fw_ver` 和 `latest_posture_class`。公网控制台打不开时，可以先让能访问 ECS 的同学帮忙核对这个接口。

   用 PowerShell 查同一接口时，把示例 API 根地址换成 A 私下发给你的实际地址。

   ```powershell
   $apiBase = 'http://公网IP:8080'
   $status = Invoke-RestMethod -Uri "$apiBase/api/v1/device/neck-001/status" -TimeoutSec 8
   $status.data | Select-Object device_id, latest_ts, last_seen, fw_ver, latest_posture_class
   ```

3. **日报和看板**。在浏览器把路径换成 `/api/v1/report/daily?device_id=neck-001`。现有 `0.2.0-bench` 固定上报 `posture_class=3`（非佩戴）、`bad_duration_s=0`，**日报监测时长、低头时长、有效事件数和佩戴次数仍可能为 0**。这一轮看 `latest_ts` 是否更新。业务固件交付后，再用真正的佩戴、低头、摘下报告验收统计。
4. **记结论**。串口和 IoTDA 能对上但 ECS 没更新，拿时间戳找 A 查规则匹配、转发和后端日志。ECS 能对上但前端显示旧数据，先刷新，再检查前端指向的 API 和设备 ID。多人联调时按约定轮流上报，同一个设备 ID 避免同时被测试客户端和真机使用。

| 上报卡在哪一步 | 先查什么 |
| --- | --- |
| Windows 找不到 COM 口 | 确认是 USB 数据线，重新插拔后观察设备管理器；串口提示被占用时关闭其他 monitor 或串口桥接 |
| 有串口输出，缺 `WIFI CONNECTED` | 查热点名称和密码是否与这份固件一致，频带是否为 2.4 GHz |
| 有 Wi-Fi，缺 `TIME SYNC OK` | 查热点能否共享互联网、NTP 是否可达 |
| 已校时，缺 `IOTDA CONNECTED` | 核对设备 ID、实例专属域名和原始设备密钥。留脱敏错误行给 A |
| MQTT 在线，按 `s` 还没报文 | 检查 `BENCH_REPORT_ENABLED=1`、`WINDOW READY`、60 秒间隔及串口中是否有拒绝提示 |

## 网站打不开时怎么继续

| 你能做到哪一步 | 继续操作 |
| --- | --- |
| 只有华为云控制台打不开 | 继续用热点和串口发真机报告。能访问 ECS 就查 `latest_ts`。把同一笔时间戳发给 A，由 A 核对 IoTDA 页面 |
| 控制台和 ECS 都打不开，设备仍有正常的热点出网 | 记录串口 `REPORT_JSON`、PUBACK 和时间戳，交给 A 查云端。Windows 上还可走已有 USB 实时联调，查看本机后端和页面 |
| 设备热点也出不了网 | 先验证实时串口、校准和角度变化。当前固件生成 bench 报告需要 SNTP 与 MQTT 在线，这种情况下可用仓库留存的历史报文验证本地入库，另约网络可用时补真机云端验收 |

已经配过 Windows D 盘联调环境时，在资源管理器进入 `固件\imu_bringup\tools`，**先退出串口监视器**，再双击 **start_live_monitor.cmd**。浏览器打开 **http://127.0.0.1:5173/**，查看「串口已连接」「Pitch / Roll」「最后成功入库」。点 **立即同步一次**可申请新报文，仍受校准、联网和限频条件限制。当前脚本默认 **COM14**，别的端口按复现说明调整。结束时双击 **stop_live_monitor.cmd** 释放串口，需要停后端时再双击 **stop_local_backend.cmd**。[首次准备 D 盘依赖与隔离副本](固件/imu_bringup/README.md#在-d-盘复现本地联调环境) · [串口实时联调和证据](固件/imu_bringup/实时串口联调_20261108.md)

## 无设备也能跑的本地后端与前端

### 先看懂数据怎么走

挂脖设备像是在给你记一本姿态日记。固件记录一个姿态事件，后端保存这条记录并计算日报，网页再把日报里的数字和趋势画出来。

| 组件 | 平时做什么 | 本地练习时做什么 |
| --- | --- | --- |
| 固件（`固件/`） | 读取传感器、判断姿态，以 MQTT 把上报发给华为云 IoTDA | 你在 PowerShell 里生成一条模拟记录，扮演设备上报方 |
| 后端（`云端/`） | FastAPI 接收 IoTDA 转发的上报，保存记录，按设备和日期统计 | FastAPI 跑在你的电脑上，把记录存在一个 SQLite 文件里 |
| 前端（`前端/11.5/`） | Vue 看板查询后端，显示个人数据和群体排行 | 看板查询你这台电脑上的后端，展示你手动发的那条数据 |

```text
真机链路：设备 → 华为云 IoTDA → 云端后端 → 数据库 / 日报 → 看板
本地链路：你手动发一条模拟上报 → 本机后端 → SQLite / 日报 → 本机看板
```

本地练习覆盖**接收、保存、统计、展示**四段。这条路线在 Windows 上用项目源码、Python、Node.js 和浏览器就能走完，初装依赖时需要包源或可用的缓存。烧录、热点配网、MQTT 登录和 IoTDA 规则触发的验证见[真机联调](#真机联调)。

**先记住两个门牌号。** `127.0.0.1` 代表这台电脑自己。`8081` 是后端，负责收数据、算数字。`5179` 是前端，负责把数字展示给你。曾经用于联 ECS 的 `5178` 是另一套演示地址。

跑通后想沿着记录读代码，可以从接收入库的入口开始，再顺着日报计算和前端查询往下看。[接收上报](云端/app/api/iotda.py) · [保存记录](云端/app/services/ingest.py) · [计算日报](云端/app/services/stats.py) · [看板查询](前端/11.5/src/api.js)

### 6. 准备电脑并启动本地后端

**先找到项目根目录。** 打开 Windows 文件资源管理器，进入团队给你的源码文件夹。如果源码是 ZIP，先右键选 **全部解压缩**，再打开解压目录。这一层应该同时看得到 `README.md`、`云端`、`前端` 和 `固件`。点资源管理器上方的**地址栏**，输入 `powershell` 并回车，把弹出的窗口叫作**窗口 A**。

先检查需要的软件。在窗口 A 逐行执行：

```powershell
python --version
node --version
npm.cmd --version
```

每条命令都应显示版本号。Python 用于运行后端，Node.js 和 npm 用于启动前端。如果先练到第 8 节，只需要 Python。遇到命令找不到时，安装相应软件后重新打开 PowerShell，再试一次。

**第一次准备后端依赖。** 在窗口 A 逐行执行，等安装完成再继续：

```powershell
Set-Location -LiteralPath '.\云端'
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

第一行进入后端目录，第二行给这个项目创建独立的 Python 环境，第三行按照项目的清单安装依赖。以后打开新窗口复跑，只要再次进入 `云端`。已有可用的 `.venv` 时直接执行下面的启动段。

**启动后端。** 窗口 A 仍在 `云端` 文件夹，粘贴下面整段：

```powershell
$demoDb = (Join-Path (Resolve-Path -LiteralPath '.\.venv').Path ('neckmon-demo-' + (Get-Date -Format 'yyyyMMdd-HHmmssfff') + '.db')).Replace('\', '/')
$env:DATABASE_URL = "sqlite:///$demoDb"
$env:REDIS_URL = 'redis://127.0.0.1:1/0'
$env:EVENT_SPOOL_PATH = "$demoDb.events.jsonl"
$env:REPORT_WINDOW_S = '60'
$env:CORS_ORIGINS = 'http://127.0.0.1:5179'
Write-Host "本次数据库：$demoDb"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8081
```

这段命令在本机的 `云端/.venv` 文件夹里给本次练习分配一个新的 SQLite 文件，使用 Redis 不可用时的降级模式，并允许本机 `5179` 的网页读取接口。`.venv` 和其中的练习数据库会被 Git 忽略。配置只作用于这个 PowerShell 及其启动的程序。最后一行启动 FastAPI 后，看到 `Uvicorn running on http://127.0.0.1:8081` 就**留着窗口 A**。它一直占着窗口是因为后端正在等你发请求。

**确认后端已开门。** 在浏览器地址栏打开[后端接口清单](http://127.0.0.1:8081/openapi.json)。看到一页 JSON 就成功了。如果你想看可点击的接口列表，再打开 [Swagger 接口操作页](http://127.0.0.1:8081/docs)。接口清单能打开而 Swagger 空白，通常是 Swagger 的外部页面资源没有加载，下一节用 PowerShell 就能发数据。

### 7. 发送一条模拟姿态记录

**先生成记录。** 保持窗口 A 运行。再从 Windows 开始菜单打开一个 PowerShell，叫它**窗口 B**。在哪个目录打开都可以。粘贴这段后，窗口会打印本次的 `ts`，先记下来。

```powershell
$ts = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
$sid = '{0:x12}' -f $ts
$badSeconds = 15
$json = @"
{"resource":"device.property","event":"report","notify_data":{"header":{"device_id":"smoke-iotda"},"body":{"services":[{"service_id":"posture","properties":{"ts":$ts,"session_id":"$sid","posture_class":2,"bad_duration_s":$badSeconds,"pitch":2850,"roll":120,"motion_var":340,"battery":88,"fw_ver":"demo-local","trigger":2,"ts_valid":1}}]}}}
"@
"本次上报的 ts = $ts"
```

这一步只生成了一张符合 IoTDA 转发格式的 JSON 记录单。外面的 `notify_data` 是消息包装，里面的 `properties` 是姿态数据。先认识这几个字段就够了：

| 字段 | 这次填了什么 | 后端拿它做什么 |
| --- | --- | --- |
| `device_id` | `smoke-iotda` | 识别记录属于哪台设备，后面用同一个 ID 查询 |
| `ts` | 命令生成的时间戳（秒） | 确定记录发生时间，也用来认出你刚发的这笔 |
| `session_id` | 命令生成的佩戴会话编号 | 把同一次佩戴的记录归在一起 |
| `posture_class` | `2`（重度低头） | 将这条姿态计入不良时长 |
| `bad_duration_s` | `15` | 模拟这段记录里的不良姿态持续了 15 秒 |

**再把记录交给后端。** 下面两种方式选一种。`POST` 可以理解为「交一条数据给系统」，两种方式都把同一张记录单交给同一个接收接口。

**方式一 · PowerShell 直接发。** 网页资源被拦时用这一种。在窗口 B 执行：

```powershell
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8081/api/v1/iotda/push' -ContentType 'application/json' -Body $json
```

预期结果是 `result_code` 显示为 `0`。此时进入第 8 节核对这条记录。

**方式二 · 用 Swagger 点按钮发。** 适合录下手动上报的过程。

1. 回到窗口 B，执行 `Set-Clipboard -Value $json`，把刚才的记录复制到剪贴板。
2. 打开 [Swagger 接口操作页](http://127.0.0.1:8081/docs)，向下找到 **IoTDA 回调**。点绿色的 **POST /api/v1/iotda/push** 这一行展开。
3. 点 **Try it out**，再点 **Request body** 下方的大输入框。按 `Ctrl+A` 选中示例内容，按 `Ctrl+V` 粘贴。
4. 点蓝色 **Execute**，往下看 **Server response**。预期状态码 **200**，正文为 `{"result_code":0}`。接着查设备状态和日报。

### 8. 分两次查询，确认保存和统计

两次查询都可以直接在浏览器打开。`GET` 可以理解为「向系统读数据」。后端回调会对部分被忽略或处理失败的上报也返回 200，所以用下面两次查询做实际验收。

1. **查有没有存下来。** 打开[模拟设备状态](http://127.0.0.1:8081/api/v1/device/smoke-iotda/status)。按 `Ctrl+F` 搜 **latest_ts**，其值应等于窗口 B 刚打印的 `ts`。这个字段来自库里该设备最近的一条记录。还可以核对 `device_id` 为 `smoke-iotda`、`fw_ver` 为 `demo-local`、`latest_posture_class` 为 `2`。在线标记依赖 Redis 的短期状态，本地练习以 `latest_ts` 和日报为准。
2. **查有没有算进去。** 打开[模拟设备日报](http://127.0.0.1:8081/api/v1/report/daily?device_id=smoke-iotda)。地址末尾的 `?device_id=smoke-iotda` 告诉后端你要查哪台设备。默认按北京时间查当天。在当日剩余时间足够覆盖统计窗口时，新库第一次发送应看到下面的数字。

| 在日报里搜索 | 应看到 | 为什么 |
| --- | --- | --- |
| `event_count` | `1` | 只有你手动发的这一条有效姿态记录 |
| `total_s` | `60` | 这次模拟佩戴按 60 秒统计窗口计入 |
| `bad_s` | `15` | 来自报文的 `bad_duration_s` |
| `bad_ratio` | `0.25` | 15 秒 ÷ 60 秒，网页会显示成 25% |

**发送后立即查询即可。** 60 秒是统计窗口。若正好在北京时间零点前后练习，确认日报的 `date`，必要时在链接末尾加 `&date=YYYY-MM-DD` 查上报当天。跨日边界的监测时长按当天范围截断。

到这里就完成了后端联调。现在你可以自己说清楚三个结果各证明到哪儿：回调响应说明请求已到达，`latest_ts` 对得上说明事件已保存，日报有相应数字说明事件已经参与统计。

### 9. 打开个人和群体看板

网页会替你做类似的查询，然后把 JSON 里的数字画成卡片和图表。第 8 节的数据还在窗口 A 对应的数据库里，前端启动后可以直接读取。

1. 在资源管理器打开项目的 **前端 → 11.5**。选中整个 `11.5` 文件夹，按 `Ctrl+C`，再去桌面或自己选的演示目录按 `Ctrl+V`。打开**副本**，确认这一层有 `package.json`、`package-lock.json` 和 `src`。
2. 进入副本的 **src**，右键 **api.js → 打开方式 → 记事本**，或用 VS Code 打开。按 `Ctrl+F` 找 `export const DEMO_DEVICE_ID`，把这一行改成下面这样，按 `Ctrl+S` 保存。它决定个人视图查哪台设备。

   ```js
   export const DEMO_DEVICE_ID = 'smoke-iotda'
   ```

3. 回到副本的 **11.5** 文件夹，也就是看得到 `package.json` 的那层。点资源管理器地址栏，输入 `powershell` 并回车。把这个窗口叫作**窗口 C**。执行下面的命令：

   ```powershell
   npm.cmd ci
   $env:VITE_API_BASE = 'http://127.0.0.1:8081'
   npm.cmd run dev -- --host 127.0.0.1 --port 5179 --strictPort
   ```

   第一行按锁定清单安装前端依赖，装好后复跑可以跳过。第二行告诉看板**去哪里问**，填的是后端根地址。第三行打开前端，直到退出为止。看到 `Local: http://127.0.0.1:5179/` 后，保持窗口 A 和窗口 C 都开着。
4. 打开[本地看板](http://127.0.0.1:5179/)。点左侧 **个人视图**，查看 **今日低头总时长**，应为 **15 秒**。再在 **设备状态** 卡看 **最后上报**，对照这次实际发送的时间。点左侧 **群体视图**，找到 `smoke-iotda`，应看到 **低头 15 秒、监测 1 分钟、25.0%**。如果页面上有旧数据，先按 `Ctrl+R` 刷新。

**三个使用场景用同一套前端。** 本节的本地联调从本机后端取数据。要看静态样例，可在未配置 API 根地址的环境里启动，页面会标注「示例数据」。要看 ECS 上的数据，在窗口 C 启动前填云端负责人给你的 ECS 根地址，并把副本的设备 ID 改成该实例里要查看的设备。根地址末尾只保留端口，无需附加 `/api/v1`。

### 10. 排错、换电脑复现和自测

| 看到什么 | 先做什么 |
| --- | --- |
| 执行安装命令找不到文件 | 看 PowerShell 提示符的当前目录。后端安装要在能看到 `requirements.txt` 的 `云端` 文件夹，前端安装要在能看到 `package.json` 和 `package-lock.json` 的 `11.5` 副本 |
| 安装卡住或下载失败 | 看窗口提示是哪一个包源无法访问。可以用团队环境中已有的可用包源或缓存，安装完成后再继续 |
| 后端启动时报 `address already in use` 或 `WinError 10048` | 检查是否已经开了一个本地后端。属于自己本次练习的旧窗口可以按 `Ctrl+C` 停掉，再启动窗口 A |
| Swagger 空白，接口清单有 JSON | 按第 7 节使用 PowerShell 发送 |
| 发送时报无法连接 | 检查窗口 A 是否还在运行，地址是否是本机 `8081` |
| 回调返回 200，`latest_ts` 为空或还是旧值 | 先核对设备 ID，再看窗口 A 有无「报文解析失败」或「属性校验失败」。重新生成完整报文再发送 |
| 重发后日报条数没有变 | 同一个设备的同一个 `ts` 会去重。要模拟一条新记录，隔一秒重新执行第 7 节的生成段，再发送 |
| 上报时间对，日报仍为零 | 核对查的是 `smoke-iotda`、日期是上报当天，并核对报告里的 `posture_class` 是 `2`。真实设备的 `class=3` 是非佩戴，会出现在设备状态里，但不计入有效姿态统计 |
| 接口数字对，看板显示「示例数据」或其他设备 | 确认浏览器打开的是 `5179`。检查前端副本的 `DEMO_DEVICE_ID` 和窗口 C 的 `VITE_API_BASE`。修改 API 根地址后，在窗口 C 按 `Ctrl+C` 再启动 |

**换一台 Windows 电脑。** 拿同一版本的完整源码，在对方电脑准备 Python 和带 npm 的 Node.js，从第 6 节找到对方自己的项目根目录。后续的 `127.0.0.1` 地址照抄，它会指向他自己的电脑。分别安装 Python 和前端依赖，设备密码、云账号和你电脑的 SQLite 文件在本地练习中都用不到。若要证明两台电脑复现一致，双方各用新库发送一次，核对各自的 `latest_ts` 和 **1 条／60 秒／15 秒／25%**。

**做一个自测。** 在窗口 A 按 `Ctrl+C`，再次执行第 6 节的启动段，创建一个空库。把第 7 节生成段的 `$badSeconds = 15` 改成 `$badSeconds = 30`，执行整段后发送一次。先猜结果，再核对日报和看板。预期是 **1 条、60 秒监测、30 秒低头、50%**。这次改变的是上报内容，日报负责计算，前端负责展示。

**结束练习。** 在窗口 C、窗口 A 依次按 `Ctrl+C`。演示用的 SQLite 文件还在窗口 A 打印的位置。下次重新执行第 6 节启动段会创建新库，适合从零开始复现或录屏。

## 分工与验收

| 角色 | 工作范围 | 第一次联调交什么 |
| --- | --- | --- |
| A · 云端 | [云端](云端/README.md)、IoTDA、ECS、规则和接口 | 给出设备 ID、API 地址与联调所需信息，核对同一 `ts` 的转发、入库与查询。使用 [ECS 部署说明](云端/deploy/README.md) 处理服务 |
| B · 固件 | [固件](固件/README.md)、烧录、配网、串口和 MQTT | 提交固件版本、Git 提交号、脱敏日志、一组 `device_id / ts / session_id`，并标明通过到哪一层 |
| C · 前端 | [前端](前端/README.md)、个人和群体视图 | 用同一设备 ID 核对画面和接口，记录前端运行命令及截图 |

仓库协作看 [AGENTS.md](AGENTS.md)。冻结字段或接口签名有变更，先同步三方并更新接口契约第 8 节。未验收的改动在各自分支工作，保持 `main` 可运行。

**当前进度（2026-12-03）**。IoTDA 的 HTTP 连通性测试已送达 ECS，`smoke-iotda` 公网数据已在个人页和群体页核对。当前待办是让持板同学用 `neck-001` 跑一次真机闭环，随后推进后端优化和前端体验。初赛材料截止 **12 月 15 日 18:00（北京时间）**，见 [执行方案第 6 节](文档/华为ICT创新赛_执行方案.md#6-ddl-表)。
