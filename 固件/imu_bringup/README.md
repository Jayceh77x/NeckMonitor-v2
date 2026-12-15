# XIAO ESP32-C3 + RTrobot LSM6DS3TRC 固件与联调

## 0.4.3 开机、佩戴和上报

日常只操作电池开关。已配网时无需电脑、蓝牙客户端、USB 或 BOOT。换热点才需要重新配网。主板接着 USB 时，电池开关不能让整机断电。

1. **开机并平放。** 先开已保存的 2.4 GHz 热点。接通电池，立即将装置放在稳定的桌面，记住哪一面朝上。需要连续静止 30 秒，再积累约 5 秒有效采样。晃动会使校准重新计时，首次使用可预留约 1–2 分钟。联网和校时同时进行。
2. **戴好并平视。** 按采集时的方向固定，板面尽量竖直，放手后自然平视约 10 秒。固件以第一段连续稳定的 5 秒作为平视参考，生成新会话并主动上报类别 0。避免拿在手里静止或刚戴上就低头。换位置后应先放回桌面结束本次会话，再重新佩戴。
3. **使用和结束。** 稳定的姿态变化会触发上报。摘下后将装置按开机时同一面朝上、同一角度平放桌面，正常联网时等约 10–15 秒，收到类别 3 后再关电。若仍有待发数据需等补传完成。直接切断电源会丢失待发事件，无法补发结束标记。

### 构建和核对

- 使用[无线采集版的构建方法](无线采集.md)，启用 `-DNECKMONITOR_CAPTURE=ON`。在私有配置中填写设备认证和配网参数，并设置 `BENCH_REPORT_ENABLED=1`。仅启用 `NECKMONITOR_BLE` 不会启用自动佩戴。模板默认关闭上报，串口启动日志应有 `AUTO WEAR enabled=1`。
- 已配好的电脑可在蓝牙窗口内运行 `python tools/wireless_capture.py link`，只读检查 Wi-Fi、校时、MQTT、采样窗和最近确认的事件。无需先清除 NM1 记录。串口看 `CALIBRATION OK`、`WINDOW READY`、`STATUS wifi=1 ts_valid=1 mqtt=1`、`WEAR START` 和 `WEAR END`。首次校时没有响应会每 30 秒重试，默认时间源在两个域名之间切换，自定义时间源保持不变。
- `REPORT PUBACK CONFIRMED` 表示 MQTT 确认。再用 `REPORT_JSON` 中的 `ts` 和 `session_id` 对照 ECS 状态接口的 `latest_ts` 和 `session.session_id`，用当日日报的 `bad_total_s` 核对增量。后端在线键有效期 300 秒，长时间平视或待机时页面可能显示离线。该状态不能单独用来判断 MQTT 是否断开。
- 调试保留串口 `w`、`x` 和 `s`，分别用于手动开始、结束和同步。采集版双击 BOOT 可手动切换会话。手动开启的会话需要手动结束。手动停止后先放回桌面，再次佩戴才会自动开始。

### 设备计算与边界

- 校准时，单帧异常和采样中断仍会清空参考。每 20 帧再检查一秒均值的偏移和整个窗口的方差，减少桌面轻微振动引起的反复重置。
- 使用 101 个连续采样点。两轴相对桌面的角度差平方和开方至少 25°，且各轴相对窗口均值偏差在 4° 内时建立佩戴参考。回到桌面朝向 17° 内约 0.25 秒，或大幅翻转并伴随重力方向明显变化时，暂停计时。
- 连续稳定约 5 秒才自动结束。原判据为两轴各在 ±12° 内且加速度方差和小于 0.00005 g²。0.4.2 也接受整个窗口都在 17° 内、两轴各自的最大值与最小值之差均小于 1°、加速度方差和小于 0.0005 g² 的放置状态。仅凭 IMU 不能可靠区分手持、滑动和实际佩戴。
- 按本机固定方向，前倾角取平视参考横滚角减去当前横滚角并处理 ±180° 跨界，侧倾角取传感器俯仰角相对参考的变化。佩戴上报采用最近 21 帧中位数，单位 0.01°。CSV 仍为原传感器坐标。前倾达到 15° 和 35° 分别进入 1、2 档，回落阈值为 13° 和 33°。持续 2 秒才确认切换。固件用实验阈值分类，不能作为人工标注。
- 持续低头每新增 60 秒上报一次。无变化的平视不发心跳。切换时先按末次匹配的低头样本结算剩余整秒，再发送新状态。云端只累计类别 1、2 的增量。手动和自动共用未上报秒数。有效窗口中断时不跨缺口计时。电量 255 表示未测。原始六轴数据留在本地。
- 0.4.3 在轻度与重度低头之间切换时保留不足一秒的余量。恢复平视或摘下后结束本段累计。仅改变时长计算，分类阈值和云端字段不变。
- 首次校时前不创建会话。校时后断网，事件按顺序暂存在 RAM，队列最多 200 条。普通事件在队列满或内存不足时仍可能丢弃并记录 `WEAR DROP`。0.4.3 单独暂存摘下时最后一笔增量和结束标记，队列腾出位置后按序加入，内存紧张时可用预留节点。两条都入队前保持结束中，暂不启动下个会话。出队以 QoS 1 确认为准。重连后按序补传，发送至少间隔 1 秒，保留原始时间戳和会话 ID。当前构建未实现 03:00 每日基线、无事件深睡和掉电持久化。关机前应先确认补传完成。

### 2026-12-14 纯电池实测（北京时间）

XIAO ESP32-C3 与 LSM6DS3TR-C，固件 0.4.2。已保存的热点可用。电脑用认证蓝牙读取设备状态，用 ECS 接口核对会话，未通过电脑触发上报。19:11:58 读到 Wi-Fi 已连，19:12:01 已校时，19:12:02 已连 MQTT，19:12:31 采样窗就绪。

| 设备事件时间 | 实际情况 | ECS 状态序列 | 新增不良秒 |
|---|---|---|---:|
| 19:13:08–19:13:46 | 戴好、低头、放回桌面 | 0 → 2 → 2 → 3 | 2 + 12 |
| 19:13:57–19:14:09 | 再次拿起或戴回、放回桌面 | 0 → 3 | 0 |

6 条 MQTT 确认与 ECS 的设备时间、会话和类别逐条匹配，结束时待发和丢弃均为 0。日报事件数从 24 到 28，另两条结束标记未计入，日报累计不良时长从 170 秒到 184 秒。19:19:11 查到业务在线字段已过期，板端仍保持 MQTT 连接。

这两次放桌由佩戴者确认。0.4.2 该轮没有同一次佩戴内的低头后恢复记录，0.4.1 已观察到一次完整恢复。待机时采样窗曾短暂失效后重新就绪。测试记录用于验证传输，不能代替连续采样质量、角度精度、续航或算法效果验收。0.4.0 早期测试中摘下动作额外计入约 12 秒，历史数据保留，统计时应排除联调会话。

### 同一会话的网页联调

当晚再次用电池开机，19:42:45 确认联网、校时、IoTDA 和采样窗均已就绪。设备在一次佩戴内完成平视、低头、恢复和摘下。下表来自浏览器读取真实 ECS 个人接口的记录，时间均为北京时间。

| 设备事件 | 网页首次观察 | 页面状态 | 会话累计低头秒数 |
|---|---|---|---:|
| 19:43:30 | 19:43:32 | 平视 | 0 |
| 19:43:34 | 19:43:36 | 轻度低头 | 2 |
| 19:43:41 | 19:43:44 | 重度低头 | 4 |
| 19:44:07 | 19:44:10 | 恢复平视 | 22 |
| 19:44:50 | 19:44:52 | 已摘下 | 22 |

设备累计收到 6 次 MQTT 确认，待发和丢弃均为 0。19:44:00 的低头增量为 18 秒，补报后紧接着上报平视。网页每 2 秒查询一次最新状态，观察到 5 次变化。日报累计低头从 184 秒增至 206 秒，与会话增量一致。未独立计时，装置可能轻微滑动。19:50:44 页面显示等待新上报并保留上次记录。当天建议沿用了 19:30:42 的规则文案，未观察到本次设备的 DeepSeek 成功标记。

实测页面基于 `a6453d8`。随附的[个人页补丁](evidence/20261214/personal-live.patch)已适配后续前端提交 `ffc2915`，保留数据源切换和只读预览。前端队员可在仓库根目录对该基线执行 `git apply --check 固件/imu_bringup/evidence/20261214/personal-live.patch` 复核。合并固件不会自动改动个人页。

本地设置 `VITE_DEVICE_ID`、`VITE_DEMO_MODE=false` 和 `VITE_API_BASE`。后者填团队 API 根地址，或在已转发 `/api/v1/` 的站点设置为 `same-origin`。实时联调时留空 `VITE_REPORT_DATE`。队友提供的 `/cloud` 只读预览仍按选定报告日读取日报，不请求建议接口。样例模式不显示实时姿态卡片。

## 2026-12-13 历史联调入口

- [纯电池无线采集操作与实测](无线采集.md) · [Windows 采集窗口](tools/无线采集.cmd)。独立采集版可在设备上录制 150 秒，通过 BLE 取回，保留原始 18 列 CSV。云端手动同步逻辑保持不变。
- [换板、蓝牙配网与独立供电核验](联调与独立供电核验_20261213.md)记录新板实测和整合分支编译结果。当时的 `0.2.0-bench` 需要串口请求才会同步，电池独立供电时尚无自动上报。
- [低功耗阶段一](低功耗工作记录_20261110.md) · [IoTDA 物模型核对](IoTDA物模型核对与修改清单_20261110.md) · [真机影子复验](物模型修改后真机复验_20261110.md) · [11 月 21 日历史联调摘要](evidence/20261121/)（本地 SQLite 验证，不代表正式环境已入库）。
- [M0.2 排针载板原理图与封装](../硬件交付/README.md)

### USB 串口佩戴采集

在本目录运行，Python 需安装 pyserial，窗口版还需要 tkinter。先关闭占用同一串口的监视器和桥接程序。以下两条命令任选其一，按实际端口替换 COM5。电脑仅连接一块匹配的 ESP32 USB Serial/JTAG 设备时可省略 `--port`。

```powershell
python tools/capture_sequence.py --port COM5
python tools/capture_wear_repeat.py --port COM5 --device-code neck-001
```

第一条录制五个连续动作，每段 8 秒。第二条录制 150 秒，另存动作时间表，支持旁人观察标记。单段手动标注参数见 `python tools/capture_pose.py --help`。连续采集保留 18 列表头，CSV 第 1 行为表头，第 2 行为相对时间起点，`uptime_us` 是开机以来的微秒数。提示区间和实际观察标记分开使用，采样行号包含首尾。

输出留在 Git 忽略的 `固件/_tmp/pose-capture/`。原始六轴数据及串口日志仅用于组内离线分析，禁止提交凭据、原始采集目录或烧录镜像。

## 首次调试

这是独立的 ESP-IDF 调试工程，用于面包板检测、六轴读取、静止校准后的姿态角检查、Wi-Fi/SNTP 和 IoTDA 联调；原始厂家资料未改动。
使用 ESP-IDF 新 I2C 主机接口；当前依赖与实测环境为 ESP-IDF 6.1，不在 Arduino IDE 中编译。
本机已安装 ESP-IDF v6.1、RISC-V GCC 15.2.0、CMake 4.0.3、Ninja 1.12.1
及独立 Python 环境，并安装了 VS Code 官方 ESP-IDF 扩展。
2026-11-07 已编译并烧录通过，写入哈希校验成功，XIAO 可正常启动。
接线修正后实物检查通过：0x6A 应答、WHO_AM_I=0x6A，六轴数据连续输出；CS 留空（使用板载上拉）。
本次采集 696 条样本、覆盖 34.75 s，实测输出 20.0 Hz，未发现读取错误。

本轮完整工作说明见 [2026-11-08 工作日志](../日志-2026-11-08.md)。接线和固件构建见下文；换电脑运行页面联调时，先完成 [D 盘环境准备](#在-d-盘复现本地联调环境)。精选脱敏结果保存在 [evidence/20261108](evidence/20261108/)，原始 CSV、完整串口日志、数据库及包含凭据的构建产物留在本机 D 盘。

## 新版固件：静止校准与角度检验

2026-11-08 已加入静止零偏校准和重力方向互补滤波，并通过 ESP32-C3 编译、主机算法测试及 5733 条实测数据回放。
随后已通过 COM14 烧录新版，三个分区写入哈希校验通过；实物输出 `CALIBRATION OK`，并持续输出稳定的相对角度。
新版已完成一轮实物动态倾斜，校准和两轴响应通过；最后相对角约 2.89° / 1.90°，用户确认只是大致放回。因暂时无法可靠固定模块，按用户要求暂缓回零复测，继续推进数据链路；回零和已知角度精度均未验收。
详见 [新版姿态角检验记录](姿态角检验记录_20261108.md)；之前的自由倾斜检验记录对应旧版原始数据固件。
本轮日志为 `D:\Espressif\measurements\log.neckmonitor_imu_bringup.20261108110524.txt`，监视器正常退出时完成缓冲写入。
已读取到的校准和角度控制台快照保存在 `D:\Espressif\measurements\posture_console_snapshot.txt`。

1. 双击 `open_idf.cmd`，在打开的终端执行下面的 `build`、`flash monitor` 命令。
2. 接线保持不变，IMU 平放在稳定桌面上。上电后连续静止约 30 秒；明显动作、静止窗口波动过大或采样中断会清空校准进度。校准中角度 CSV 为 `nan`。
3. 等待 `CALIBRATION OK`；该时刻之前不要开始倾斜。它表示陀螺零偏已估计，当前传感器方向被记录为本次桌面参考零点。
4. 查看每秒一行的 `TILT: pitch_rel=... roll_rel=...`。分别沿模块两个方向缓慢倾斜约 20～40°，各保持 5 秒，再放回原来的位置和方向。
5. 检查静置时数值是否稳定、倾斜是否响应、回到同一位置后相对角度是否接近零。短时偏差超过约 2°、持续漂移或校准一直反复时，保存日志进一步排查；这里的 2° 是本轮排查参考，不是角度精度验收标准。
6. 按 XIAO 的 RESET 或重新上电重新校准。校准值仅在 RAM 中，不会跨断电保存。

`pitch`/`roll` 依照传感器坐标轴定义，不自动等同于人体前屈/侧倾；`*_rel` 是相对起始俯仰/横滚的角度差。
本节记录 11 月 8 日的角度检验。当前版本另按本文开头的佩戴方向和中立位计算姿态，不输出航向角。
静止检测不能可靠识别所有恒速转动，校准时仍必须将模块实际放稳。

主要源码：`main/main.c` 负责 I2C 读取与串口显示，`main/posture.c` 负责校准与估角，
`main/posture.h` 的 `POSTURE_CAL_SECONDS` 定义静置时间（当前 30 秒）。

## 手机蓝牙配网

ESP-IDF 6.1 的配网版本通过乐鑫 `espressif/network_provisioning` 1.4.0 接收手机发来的 Wi-Fi 配置。连接热点并获得 IPv4 后，终端将该配置保存到 NVS。校时、IoTDA 登录和姿态上报继续走 Wi-Fi。验收使用可直连互联网的 **2.4 GHz WPA2-Personal** 路由器或热点。

### 首次烧录

1. 在本目录复制 `.env.example` 为本地 `.env`。给每台设备设置单独的 `BLE_PROV_POP`，可用 `python -c "import secrets; print(secrets.token_urlsafe(12))"` 在本机生成。配网时手机要输入这个码。需要验收云端时按下文填本机的 IoTDA 参数。
2. 首次配网测试将 `WIFI_SSID` 和 `WIFI_PASSWORD` 留空。如果填写了两项，可将预配热点作为演示备用网络。用独立目录构建 BLE 版。

   ```powershell
   $bleBuild = 'D:/Espressif/builds/neckmonitor-ble'
   idf.py -B $bleBuild "-DSDKCONFIG=$bleBuild/sdkconfig" -DNECKMONITOR_BLE=ON build
   idf.py -B $bleBuild -p COM14 flash
   ```

   按实际存在的端口替换 `COM14`。使用 `flash` 保留 NVS。原预配热点演示版仍可在原构建目录用常规命令构建，`NECKMONITOR_BLE` 默认关闭。BLE 版生成头和烧录文件也含私有配置，只留在本地。

### 更换 Wi-Fi

1. 手机安装乐鑫 ESP BLE Provisioning，打开蓝牙和应用要求的扫描权限。安装入口为 [Google Play](https://play.google.com/store/apps/details?id=com.espressif.provble)、[Android 官方 APK](https://github.com/espressif/esp-idf-provisioning-android/releases/tag/Provisioning_App_Release_2.2.3) 和 [App Store](https://apps.apple.com/us/app/esp-ble-provisioning/id1473590141)。
2. 用电池上电。没有已保存配置且没有演示热点配置时，设备会自动广播三分钟。有旧配置时，等板子启动后长按 **BOOT** 至少 3 秒再松开，设备会重新打开配网窗口。BOOT 用的是 XIAO 自带按钮，**开机或按 RESET 时松开 BOOT**。
3. 在 App 里手动搜索并选择 BLE 设备 `PROV_NM_XXXXXX`，后六位对应 Wi-Fi MAC 的末三字节。Android 在扫码页点 **I don't have a QR code** 可进入搜索。按 App 提示输入本机的 `BLE_PROV_POP`，然后选新的热点并输入密码。可通过串口的 `BLE_WIFI_READY name=...` 在首次烧录时核对设备名称。
4. App 提示成功后，关开电池开关确认设备能自动重连。输错密码时先等 App 报错，再重选热点并重试。超时后设备关闭 BLE，并尝试最近一次成功保存的网络或演示热点。需要继续换网时，再长按 BOOT 后松开。

### 验收

- 使用两组不同的 SSID 和密码。全程用电池给终端供电，分别通过同一个手机 App 完成首次配网、换网及错误密码后重试。
- 看到 App 报告配网成功后，从热点设备列表确认终端取得地址。断电再开机，确认终端直接重连到刚设置的网络。
- 不输入新密码，让换网窗口超时，检查终端重新连接到之前保存的网络。串口有条件时可核对 `BLE_WIFI_SAVED` 与 `WIFI CONNECTED`。App 的成功提示对应取得 IPv4，IoTDA 登录仍需查看 `IOTDA CONNECTED` 或云端设备状态。
- `BENCH_REPORT_ENABLED` 和串口 `s` 的手动上报流程沿用现有固件。云端验收用原来的 MQTT、IoTDA 物模型和 ECS 联调方法。

## Wi-Fi 与网络校时

`main/network.c` 在后台连接 WPA2 热点并通过 SNTP 获取真实 Unix 时间。网络重试不放在 IMU 采样循环中；失去连接后采用最长 30 秒间隔重试，重新获得 IP 后重启 SNTP。
联网状态同时检查事件位、netif 状态和当前 IPv4；校时状态仅在收到合理时间范围的 SNTP 回调后置位，未校时时保持 `ts_valid=0`。

本机已配置 Windows 的 2.4 GHz 移动热点，校园网账号不进入设备固件。Wi-Fi 配置保存在本目录 `.env`，该文件已被 Git 忽略。
预配热点版本可复制 `.env.example` 为 `.env` 后填写 `WIFI_SSID`、`WIFI_PASSWORD` 和可选 `NTP_SERVER`。预配版本留空 SSID 时只运行 IMU 测试。手机配网使用上面的独立构建选项。

构建时 `tools/generate_network_config.py` 校验 UTF-8 字节数和密码格式，将私有配置生成到外部构建目录 `D:\Espressif\builds\neckmonitor-imu\generated\network_config.h`。
生成头及固件二进制包含私有配置，保存在本地。常规预配热点构建将 Wi-Fi 配置放在 RAM。BLE 版本只把成功获得地址的配置作为下次启动的已验证配置保存在 NVS，代码不自动擦除整块 NVS。

烧录后检查以下标志：

```text
WIFI CONNECTED: IPv4=...
TIME SYNC OK: UTC=... unix=... ts_valid=1
STATUS wifi=1 ts_valid=1 mqtt=0
```

`WIFI CONNECTED` 只代表已获得热点地址；`TIME SYNC OK` 代表至少 NTP 服务可达。IoTDA 登录另看 `IOTDA CONNECTED` 和 `mqtt=1`；属性保存还要检查下面的设备影子证据。
已有18列调试CSV继续使用开机微秒时间；正式 JSON 的 Unix 时间由 `network_get_unix_time()` 提供，两者不混用。
2026-11-08 已完成实物重启验证：约 3.4 s 获得 IPv4、8.7 s 校时；961 条样本覆盖约 48 s，输出约 20 Hz，无超过 75 ms 的间隔或读取错误。
详见 [联网校时检验记录](联网校时检验记录_20261108.md)。

## IoTDA 安全登录

`.env` 可配置 `IOTDA_HOST`、`IOTDA_DEVICE_ID` 和原始 `IOTDA_DEVICE_SECRET`；密钥留空时只运行 Wi-Fi/SNTP。
实际值仅存本地忽略配置及外部构建产物，源码/模板不包含真实凭据，串口不输出原始密钥或签名密码。

工程通过 ESP-IDF Component Manager 固定依赖 `espressif/mqtt` 1.1.0；组件源码位于 D 盘的本工程 `managed_components/`，缓存由启动脚本指定为 `D:\Espressif\cache\components`。
网络校时后才启动 MQTT 3.1.1，端口 8883、KeepAlive 120 秒，使用 SDK 完整根证书包及服务端域名校验。
ClientID 为 `{device_id}_0_0_{UTC小时}`，用户名为设备 ID，密码为 `HMAC-SHA256(key=UTC小时文本, msg=device_secret)` 的 64 位小写 hex。
每次开机重新校时生成配对的 ClientID/签名；同次开机重连沿用这一对值，契约的第三段 `0` 表示不校验时间戳时效。本轮不在运行中重新分配 MQTT 认证配置。
固件启动客户端前，先用官方公开测试向量自检相同 HMAC 函数；看到 `AUTH SELFTEST OK` 后才会尝试登录。

`IOTDA CONNECTED` 表示平台接受设备登录；单独登录不会产生属性推送或后端 Redis 在线键，因此前端业务在线状态仍可能为空/离线。后续新增的手动面包板同步见下一节；没有设置遗嘱。
同一设备不要同时运行电脑测试客户端与真机连接，避免互相挤下线。2026-11-08 的电脑短连接验证已收到成功 CONNACK 并正常断开，没有发布消息。
真机已完成编译烧录和安全登录验证，见 [IoTDA 登录检验记录](IoTDA登录检验记录_20261108.md)。

## 5 秒特征与手动面包板同步

`main/features.c` 计算连续 101 点、约 5 秒的滑动窗口，`main/telemetry.c` 在后台处理串口命令与同步。只有校准完成、角度有效、窗口新鲜、真实校时和 MQTT 在线时才允许报告。超过 75 ms 的窗口采样缺口会清空特征窗，不能拼接成连续 5 秒。

待机状态不会周期自动上传。本机 `.env` 已开启 `BENCH_REPORT_ENABLED=1`；模板默认 `0`。将 IMU 放稳，等 `CALIBRATION OK` 后约 5 秒看到 `WINDOW READY`，在 `idf.py monitor` 内输入 `s` 并按 Enter，同步一条新鲜窗口。重复按键合并为待处理请求，成功占用的发送时隙跨重启至少间隔 60 秒；NVS 不可用时拒绝报告。

待机时手动同步按非佩戴处理，类别 3，新增时长 0，电量 255，触发类型 2。角度是 5 秒相对桌面角度均值，横滚使用圆周均值。佩戴会话的规则见本文开头。

**motion_var 尚无三方约定，临时定义为 XYZ 三轴加速度总体方差之和（g²）×10000，四舍五入并限幅 0..32767。** 这只是可复现的联调定义，不能据此验收人体动作或风险阈值。没有修改冻结契约正文，后续应由 A/B/C 明确口径。

日志 `REPORT QUEUED` 表示已加入 QoS1 发件箱，`PUBACK` 只表示 MQTT 收到消息。收到对应 ACK 后，设备订阅的影子响应会以 `SHADOW_TOPIC` / `SHADOW_CHUNK` 输出；每片独立 base64 编码，offset/total 是原始 JSON 字节偏移。主机重组后比较 `shadow[].reported.properties` 的全部 11 字段及 `reported.event_time`，一致才确认 IoTDA 保存了本次值。影子诊断最多 3 次；ACK 和诊断都有截止时间，不自动补发原报告。

已同步 GitHub `45de6de` 的契约/后端 v1.4：A 已修复非佩戴计入不良类别和按条数估时的问题，但纯 bench session 仍可能进入会话数与监测时长。联调数据需由 A 隔离。正式佩戴还须验证低头为正的符号、戴上新建/摘下结束的会话生命周期；本轮桌面角度与测试 session 不作为业务验收。给队友的具体事项见 [面包板属性上报联调记录](属性上报联调记录_20261108.md)。

2026-11-08 已实机验证：1 条 263 字节属性上报获得 PUBACK，3 次 reported 设备影子均通过 request_id、设备 ID、11 字段及 event_time 核对。采集 1460 条、约 72.95 秒，无读取错误；启动 5 秒以后未发现超过 75 ms 的采样间隔（启动阶段有一次 122.105 ms 间隔）。这证明设备到 IoTDA 保存链路通过，后端入库与前端展示继续单独验收。

随后已在 D 盘建立独立后端环境与 SQLite，将这条已核验的真机报告回放到 A 的本地回调，实际数据库字段比对、设备查询与日报 API 通过。接口页为 `http://127.0.0.1:8080/docs`；启动/停止入口和本轮限制见 [本地后端联调说明](本地后端联调_20261108.md)。本地回放成功不等于 IoTDA 公网转发或实时串口转发已接通。

个人前端也已接入上述本地数据：`http://127.0.0.1:5173/`，桌面/手机浏览器核验通过。使用 D 盘隔离联调副本，正式 C 源码保留；页面明确标识历史非佩戴报文。操作与证据见 [本地前端联调说明](本地前端联调_20261108.md)。

后续已完成持续 COM14 → 电脑本地回调 → SQLite → 页面自动更新，并增加独立实时角度预览。刷新同一网址即可使用，重启入口为 `tools/start_live_monitor.cmd`；详见 [实时串口联调说明](实时串口联调_20261108.md)。固件无需重烧，转发保持原始统计报文及至少 65 秒请求间隔。

## 接线（断电操作）

| XIAO | IMU 模块 J4 |
|---|---|
| 3V3 | 1 / VCC |
| GND | 2 / GND |
| D5 / GPIO7 | 3 / SCK（I2C 功能为 SCL） |
| D4 / GPIO6 | 4 / SDI（I2C 功能为 SDA） |
| GND | 5 / SDO |
| 不接 | 6 / CS（模块自带上拉） |

按实物丝印核对位置；模块上的其他引脚先不接。USB 供电，电池暂不接。
实物使用 SPI 名称丝印：SDI 对应 SDA，SCK 对应 SCL；SDO 用于选择 I2C 地址。
INT1、INT2、DX、CX 本轮留空，其中 DX/CX 是辅助传感器接口。
本模块接口上拉电阻接 VCC，因此 VCC 使用 3.3V。
SDO 接地选择七位地址 0x6A；悬空时板载上拉会选择 0x6B。

## 编译与烧录

本机双击本目录的 `open_idf.cmd`，会打开配置好的 PowerShell 并进入工程目录。
也可以用 VS Code 打开 `NeckMonitor-IMU.code-workspace`，该工作区已指定安装环境和构建目录。

SDK 和工具安装在 `D:\Espressif`，不需要改动系统 Python。
由于 Windows 下构建工具对中文路径支持不完整，源码保留在当前目录，
构建输出固定放到英文路径 `D:\Espressif\builds\neckmonitor-imu`；本工程关闭 ccache。
启动脚本会设置 Python UTF-8 模式，并关闭当前终端的编译缓存。

在上述终端执行：

```powershell
idf.py --version
idf.py -B D:\Espressif\builds\neckmonitor-imu build
idf.py -B D:\Espressif\builds\neckmonitor-imu -p COM14 flash monitor
```

本次已识别到 Espressif USB Serial/JTAG 设备 `COM14`（VID 303A / PID 1001）。
若之后端口变化，替换成设备管理器中实际的端口。按 Ctrl+] 退出 monitor。
请使用 `open_idf.cmd` 打开的终端；普通终端不自动加载 ESP-IDF。
根 CMake 已锁定目标为 `esp32c3`，新建构建目录可直接执行上述 `build`。本工程也可使用 `idf.py -B D:\Espressif\builds\neckmonitor-imu set-target esp32c3` 显式重新配置，但它会重建相应配置，应在需要重置构建配置时使用；始终保留 `-B` 的英文构建路径。
工程默认启用 USB Serial/JTAG 控制台，USB 数据线直接连接 XIAO。
烧录失败时可按住 BOOT，按一下 RESET，再松开 BOOT 后重试。

本机编译产物：`D:\Espressif\builds\neckmonitor-imu\neckmonitor_imu_bringup.bin`。
编译记录：`D:\Espressif\installer\imu-build.log`。
已识别设备串口 COM14，并完成烧录、启动日志和六轴采集检查。
芯片实测 ESP32-C3 revision v0.4，内置 Flash 4 MB；为容纳 MQTT/TLS 与完整根证书包，配置已匹配实物的 4 MB，并选用内置 1500K factory 应用分区，无 OTA。
NVS、PHY 和 factory 起始地址保持原布局；本轮不执行整片擦除。
当前检测输出：`Probe 0x6A: ESP_OK`、`WHO_AM_I = 0x6A (expected 0x6A)`。
0x6B 无应答符合预期：SDO 接地时本模块地址为 0x6A。
验证日志：`D:\Espressif\measurements\log.neckmonitor_imu_bringup.20261107201141.txt`。
六轴 CSV：`D:\Espressif\measurements\imu_wiring_verified_20261107.csv`。
统计结果：`D:\Espressif\measurements\imu_wiring_verified_20261107.json`。
2026-11-08 已完成一次面包板自由倾斜检验：5733 条样本、286.600 s、20.0 Hz，
未发现读取错误或超过 75 ms 的输出间隔；俯仰、横滚方向倾斜和回平响应可见。
记录见 [面包板倾斜检验记录](面包板倾斜检验记录_20261108.md)。
佩戴校准、已知角度精度验证和长期稳定性测试待后续完成。

## 预期输出与判定

- `Probe 0x6A: ESP_OK`：总线检测到目标设备。
- `WHO_AM_I = 0x6A (expected 0x6A)`：身份寄存器正确。
- `Ready` 后输出本地调试 CSV（旧版七列之后追加角度等字段）：

  ```text
  uptime_us,ax_raw,ay_raw,az_raw,gx_raw,gy_raw,gz_raw,calibrated,angle_valid,pitch_deg,roll_deg,pitch_rel_deg,roll_rel_deg,gx_dps,gy_dps,gz_dps,acc_norm_g,acc_usable
  ```

  `calibrated=1` 表示本次校准完成，`angle_valid=1` 时角度和校正角速度可用；未就绪时这些数值为 `nan`。
  `gx/gy/gz_dps` 已减去静止陀螺零偏；原始六轴列不变。
  `acc_usable=1` 仅表示加速度模长处于 0.85～1.15 g，允许参与重力方向纠偏，不保证没有运动加速度。
- 静放时，加速度向量模长约 16384 原始计数（1 g）；陀螺接近零但有偏置。
- 转动模块时六轴数据应相应变化。

传感器内部 ODR 为 104 Hz，应用每 50 ms 读取最新数据，名义输出 20 Hz。
该版先以连续静止窗口估计陀螺零偏，再用校正角速度传播重力方向，并以加速度方向进行互补纠偏（时间常数 0.5 s）。
超过 150 ms 的采样间隔不进行跨间隔积分；等待可用加速度重新获取方向。运动加速度仍可能造成角度误差，近竖直时横滚也有欧拉角奇异性，当前用于缓慢桌面倾斜检查。
默认构建支持联网校时、手动面包板同步和显式开启的佩戴会话。启用采集构建和上报后支持自动开始与桌面结束。尚未实现六面标定或掉电持久化补传。
CSV 时间戳是开机微秒数；上报 JSON 使用经 SNTP 校时的 Unix 秒及 UTC event_time，两者不混用。CSV 仅用于本地调试。
本地 CSV 新增列不修改冻结的云端契约；旧版仅匹配七列的分析脚本需要适配新表头。
日志和 CSV 共用控制台，后续保存训练集时需要筛除日志行。

## 算法回归检查

`tests/posture_test.c` 和 `tests/features_test.c` 可用主机 C 编译器编译，不依赖 ESP-IDF。姿态测试覆盖带零偏静止、两轴旋转方向、运动重启校准、异常输入与采样中断；特征测试覆盖 5 秒窗口、方差、角度环绕、间隔失效及报文格式。默认运行合成测试，不需要历史 CSV。
本机使用已有的 D 盘 MinGW 编译器执行，通过日志保存在 `D:\Espressif\measurements\posture_firmware_host_tests_20261108.txt`。

以下命令在本工程目录执行；`gcc` 需为 PATH 中的主机 MinGW 编译器：

```powershell
New-Item -ItemType Directory -Force D:\Espressif\builds | Out-Null
gcc -std=c11 -Wall -Wextra -Werror -I main main/posture.c tests/posture_test.c -o D:\Espressif\builds\posture_test.exe -lm
& D:\Espressif\builds\posture_test.exe
gcc -std=c11 -Wall -Wextra -Werror -I main main/features.c tests/features_test.c -o D:\Espressif\builds\features_test.exe -lm
gcc -std=c11 -Wall -Wextra -Werror -I main tests/outbox_test.c -o D:\Espressif\builds\outbox_test.exe
gcc -std=c11 -Wall -Wextra -Werror -I optional/ble_wifi optional/ble_wifi/capture_store.c tests/capture_store_test.c -o D:\Espressif\builds\capture_store_test.exe
D:\Espressif\builds\outbox_test.exe
D:\Espressif\builds\capture_store_test.exe
& D:\Espressif\builds\features_test.exe
```

本机主机编译器位于 `D:\Vivado\Vivado\2019.1\tps\mingw\6.2.0\win64.o\nt\bin\gcc.exe`，可用该完整路径代替 `gcc`。不能使用 ESP32-C3 的 RISC-V 交叉编译器运行主机测试。

Python 检查在下节创建的 D 盘环境中运行，测试临时文件也放在 D 盘：

```powershell
New-Item -ItemType Directory -Force D:\Espressif\local-integration\neckmonitor\tmp | Out-Null
$env:TEMP = 'D:\Espressif\local-integration\neckmonitor\tmp'
$env:TMP = $env:TEMP
$env:PYTHONUTF8 = '1'
& D:\Espressif\python_env\neckmonitor-cloud\Scripts\python.exe -B -m unittest discover -s tests -p 'test_*.py' -v
```

可选历史回放：仅当本机仍保留 `D:\Espressif\measurements\imu_tilt_test_20261108.csv` 时，给 `posture_test.exe` 传入该路径。此回放专门检查当时的 5733 条记录，不用于任意 CSV；文件未随仓库上传。历史记录中的自然回放在 206.10 秒检测到稳定窗口，预校准后重放末尾相对角约 0.07° / -0.08°，不能替代新版实物角度验收。

若只探测到 0x6B，检查 SDO 是否真正接地；不要把身份寄存器期望值改成 0x6B。
若两个地址均失败，检查供电、共地、SDA/SCL 和 CS 电平，排针必须可靠焊接。

## 在 D 盘复现本地联调环境

下面是新电脑或尚无本地环境时的准备步骤，不是启动脚本会自动完成的安装。前提是已有 D 盘 Python、Node/npm 和 Git；固件编译另需上述 D 盘 ESP-IDF 6.1。命令以仓库位于 `D:\HUAWEIict`、Python 位于 `D:\python\python.exe` 为例，所有新依赖、缓存、临时文件与运行数据均放在 D 盘。

在仓库根目录的 PowerShell 执行一次：

```powershell
Set-Location -LiteralPath D:\HUAWEIict
$benchRuntime = 'D:\Espressif\local-integration\neckmonitor'
New-Item -ItemType Directory -Force "$benchRuntime\tmp",'D:\Espressif\cache\pip','D:\Espressif\cache\npm' | Out-Null
$env:TEMP = "$benchRuntime\tmp"
$env:TMP = $env:TEMP
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PIP_CACHE_DIR = 'D:\Espressif\cache\pip'
$env:npm_config_cache = 'D:\Espressif\cache\npm'
& D:\python\python.exe -m venv D:\Espressif\python_env\neckmonitor-cloud
& D:\Espressif\python_env\neckmonitor-cloud\Scripts\python.exe -m pip install -r .\云端\requirements.txt pyserial==3.5
& D:\Espressif\python_env\neckmonitor-cloud\Scripts\python.exe -m pip check
& D:\Espressif\python_env\neckmonitor-cloud\Scripts\python.exe -B .\固件\imu_bringup\tools\prepare_local_frontend.py
npm.cmd ci --prefix D:\Espressif\local-integration\neckmonitor\frontend
& D:\Espressif\python_env\neckmonitor-cloud\Scripts\python.exe -B .\固件\imu_bringup\tools\configure_live_frontend.py
```

已有同名环境时复用，无需再次创建 venv。准备脚本读取 Git 跟踪的 `前端/11.5`，在 D 盘生成隔离副本：基础配置调整副本 `src/api.js`、`index.html`，并生成 `.env.local`；实时预览再调整副本 `index.html`、`src/components/PersonalView.vue`，新增 `public/local-live-panel.mjs`。正式 C 目录不被这些脚本写入。设备 ID 的一行配置建议另存为 `tools/frontend_device_config.patch`，由 C 评估合并。

每次启动可双击 `tools/start_live_monitor.cmd`，或在根目录运行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\固件\imu_bringup\tools\start_live_bridge.ps1
```

浏览器打开 <http://127.0.0.1:5173/>。该入口启动本地后端、隔离前端及 COM14 串口转发；USB 角度预览与真实统计报告采用两种刷新频率，见 [实时串口联调说明](实时串口联调_20261108.md)。重新上电后先静置约 30 秒，固件报告还要求 5 秒有效窗口、热点、SNTP、MQTT 和本地 `.env` 的 `BENCH_REPORT_ENABLED=1`。停止入口为 `tools/stop_live_monitor.cmd`；它停止串口与前端，后端另用 `tools/stop_local_backend.cmd` 停止。

本地后端读取 A 的原版程序并使用独立 `data/bench.db`。Redis 未运行时，业务在线状态可能为离线；USB 预览连接状态单独显示。当前 bench 报告明确为非佩戴，风险、佩戴次数与建议不作为验收结果。IoTDA 公网 HTTP 转发、人体佩戴校准与 PCB 仍待后续工作。

### 复现入库与浏览器检查

精选影子证据为 [iotda-shadow-validation.json](evidence/20261108/iotda-shadow-validation.json)。本地后端启动后，可以将这条历史真机报告回放并检查实际 SQLite 内容；这会向独立测试数据库写入，完整匹配的已有行会跳过：

```powershell
& D:\Espressif\python_env\neckmonitor-cloud\Scripts\python.exe -B .\固件\imu_bringup\tools\check_local_backend.py --evidence .\固件\imu_bringup\evidence\20261108\iotda-shadow-validation.json --db D:\Espressif\local-integration\neckmonitor\data\bench.db --output D:\Espressif\local-integration\neckmonitor\evidence\replay-check.json
```

浏览器验证是可选检查。下列命令把 Playwright 1.65.0 安装到 D 盘测试目录，复用系统已有 Edge，不下载额外浏览器：

```powershell
$env:PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD = '1'
$env:npm_config_cache = 'D:\Espressif\cache\npm'
npm.cmd install --prefix D:\Espressif\local-integration\neckmonitor\browser-tools --save-exact playwright@1.65.0
node .\固件\imu_bringup\tools\check_live_pipeline.mjs
```

`check_live_pipeline.mjs` 要求串口和本地服务已运行，会等待一条新的真实报告，检查入库后的页面自动刷新；不要在测试期间关闭热点或触碰尚未完成校准的模块。脚本复用 `C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe`，若系统 Edge 在其他位置，需要调整本地测试副本的路径。结果、截图和临时浏览器目录在 `D:\Espressif\local-integration\neckmonitor\evidence`。`check_local_frontend.mjs` 用于历史回放阶段的浏览器检查，当前实时面板应使用前者。

### 单独采集和认证诊断

`tools/capture_wifi_test.py` 可以采集真实串口并核对设备影子。先停止实时转发与其他串口监视器，释放 COM14；在 ESP-IDF 终端、工程目录运行：

```powershell
python tools\capture_wifi_test.py 80 --port COM14 --reset --mqtt --sync
```

它会重启设备，等待校准和窗口就绪后发送一次 `s`，再记录真实响应；依赖固件现有频率限制，不保证每轮都完成报告。原始日志、CSV 与验证 JSON 保存在 `D:\Espressif\measurements`。`--analyze <已有日志路径>` 只分析文件，不打开串口。

`tools/probe_iotda_auth.py` 是可选的电脑 TLS/MQTT 登录诊断，只验证认证后断开，不发布属性。仅在真机已断电或明确离线时单独运行，避免同设备 ID 登录挤掉真机；它读取本地 `.env`，不输出密钥或签名。常规联调使用真机即可，不需要此诊断。

`tools/analyze_tilt_20261108.py` 和 `tools/analyze_posture_20261108.py` 保留历史原始七列、校准后十八列的离线统计与绘图方法；运行 `--help` 查看输入和输出参数，`--no-plots` 跳过绘图。默认使用当时本机日志及预选时间窗，原始文件未随仓库上传，更换输入须重新核对选窗。分析不会访问串口；输出与绘图缓存默认在 D 盘。需要这些可选工具时，在 D 盘环境安装本机验证版本 `numpy==2.5.4 matplotlib==3.11.2`（沿用上文 D 盘 pip 缓存）。

发布前已合入队友新前端 `729690d`，正式前端全部保留其版本；从该版本重新生成的隔离副本通过生产构建和 11 项实时链路检查，结果见 [新版兼容核验](evidence/20261108/frontend-729690d-live-check.json)。此前的 49 项基础前端结果对应更新前版本，两个阶段的证据分别保存。

## 低功耗阶段一

调试版与节能版采用独立构建目录。工程根目录运行以下命令，默认仅编译，添加 `-Flash` 才烧录。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\build_firmware.ps1 -Profile Eco
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\build_firmware.ps1 -Profile Debug
```

Eco 使用 40–160 MHz 动态调频，默认关闭连续 CSV、周期角度和影子诊断，保留采样统计与网络状态。USB 主机连接时启动会禁用自动轻睡眠，断开后需重新上电才有机会启用。独立供电下的自动轻睡眠与实际电流尚待验证。Debug 默认保持连续诊断输出。阶段记录见 [低功耗工作记录](低功耗工作记录_20261110.md)。

串口输入 `v` 并回车开启诊断，`q` 关闭诊断，`p` 打印实际电源配置及锁统计，`s` 仍按原有条件请求一次同步。实时网页桥接自动开启诊断，正常退出时恢复静默。采集 Eco 真机报告时使用以下命令，脚本结束会发送 `q`。

```powershell
python tools\capture_wifi_test.py 105 --port COM14 --reset --mqtt --sync --diagnostics
```

## 与厂家示例的关键区别

厂家 ESP32 示例中，最直接的配置改法是：

```c
// main/main.c：取消 SPI 初始化，使用 I2C。
if (LSM6DS3TRC_Init(LSM6DS3TRC_MODE_I2C) == false)

// main/lsm6ds3trc.c：XIAO 的 D4 和 D5。
#define I2C_MASTER_SDA_IO (gpio_num_t)6
#define I2C_MASTER_SCL_IO (gpio_num_t)7

// main/lsm6ds3trc.h：SDO 接地时保持原值。
#define LSM6DS3TRC_I2CADDR 0x6A
```

但厂家示例还包含经典 ESP32 的 `VSPI_HOST`、GPIO22/23、旧版 FreeRTOS
宏和未清零的配置结构体，仅改以上三处不能保证在新 ESP-IDF/C3 上编译运行。
本工程直接使用新 I2C 接口，并增加探测、身份检查、复位超时和读取错误日志。
