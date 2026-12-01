# 华为 ICT 大赛（第十一届）创新赛 赛题一 · 执行方案

> 版本：v1.1（2026-11-02 自检修订）｜ 报名截止：2026-11-30 23:59（周一）｜ 目标赛事编号：同济大学本科生学科竞赛目录 2026014
>
> 适用对象：黄嘉楚（A）+ 硬件队友（B）+ 前端队友（C）+ 指导教师（D）
>
> 本文档是**执行底稿**，不是宣传稿。所有数字都标注了来源；标「未确认」的地方就是没查到，不要当已知用。

---

## 目录

- [0. 三个必须先知道的事实](#0-三个必须先知道的事实)
- [1. 目标与成功标准](#1-目标与成功标准)
- [2. 硬件选型](#2-硬件选型)
- [3. 系统架构与数据流](#3-系统架构与数据流)
- [4. 冻结契约](#4-冻结契约)
- [5. 分工](#5-分工)
- [6. DDL 表](#6-ddl-表)
- [7. 码道 CodeArts 与自建 Skill](#7-码道-codearts-与自建-skill)
- [8. 风险表](#8-风险表)
- [9. 合规切分](#9-合规切分)
- [10. 边界情况与失败模式](#10-边界情况与失败模式)
- [11. 验收与测试](#11-验收与测试)
- [12. 假设与未决项](#12-假设与未决项)
- [13. 逐数字溯源表模板](#13-逐数字溯源表模板)
- [14. 报名检查清单](#14-报名检查清单)
- 附录 A：旧项目关键文件索引
- 附录 B：本轮自检记录（2026-11-02）
- 附录 C：关键外部链接

---

## 0. 三个必须先知道的事实

这一节是全文的地基。三条都是 2026-11-02 对本地代码与官方仓库实测出来的，不是推测。

### 0.1 旧项目的「端侧 AI」从未上线

对 `D:\projectscubemx\NeckMonitor_V1.4\NeckMonitor_V1.2_AIchuanko\MDK-ARM\NeckMonitor\NeckMonitor.map`（497,575 B）全文扫描，以下符号命中数**全为 0**：

```
neai  NanoEdge  ai_  neai_learn  neai_detect  Neo1D  IPCA
arm_math  arm_rfft  arm_cfft  cmsis_dsp
```

该 `.map` 的 `Grand Totals`：

| 项 | 大小 |
|---|---|
| Total RO | 29,224 B（28.54 kB） |
| Total RW | 2,784 B（2.72 kB） |
| Total ROM | 29,244 B（28.56 kB） |

而 `libneai.a` 光代码段就有 47,780 B——**物理上装不进 29 KB 的固件**。

再看 `Core\Src\main.c` 的 include 列表（L12–22）：

```c
#include "main.h"
#include "i2c.h"
#include "tim.h"
#include "usart.h"
#include "gpio.h"
#include "stdio.h"
#include "stdlib.h"
#include "oled.h"
```

**没有 `NanoEdgeAI.h`**。全盘搜索 `NanoEdgeAI|neai_|libneai` 在 `*.c/*.h/*.ioc/*.uvprojx/*.cbp/*.mk` 中命中 0。

### 0.2 固件里真正跑的是阈值状态机

`Core\Src\main.c`（764 行，GBK 编码）关键行：

| 行号 | 内容 |
|---|---|
| L30–33 | `MOTOR_TIM_HANDLE htim3` / `TIM_CHANNEL_1` / `TIM_PERIOD_VAL 999` / `MOTOR_MAX_DUTY 999` |
| L36–38 | `MOTOR_LV_LOW 300` / `MOTOR_LV_MID 600` / `MOTOR_LV_HIGH 900` |
| L42–44 | `MODE_SILENT 0` / `MODE_NORMAL 1` / `MODE_STRONG 2` |
| L49–51 | `TILT_PITCH_THRESHOLD 8000` / `TILT_ROLL_THRESHOLD 12000` / `MOTION_FILTER_THRESH 25000` |
| L52 | `TILT_STEADY_TIME 160`（20 Hz 下 = 8 秒） |
| L53 | `NORMAL_WARN_INTERVAL 200`（10 秒） |
| L58–63 | `KEY_PWR_PIN GPIO_PIN_1`（长按 2 s 开关机）/ `KEY_LV_PIN GPIO_PIN_2` / `KEY_DEBOUNCE_MS 2` / `KEY_LONG_PWR_MS 40` |
| L69–75 | `ACC_MAIN_I2C hi2c1` / `ACC_MAIN_ADDR 0xD6`；`ACC_SUB_I2C hi2c2` / `ACC_SUB_ADDR 0xD6`；`ACC_INIT_VAL 0x40` |
| L78–81 | `SUB_CLICK_PEAK 28000` / `SUB_CLICK_GAP_MIN 4` / `SUB_CLICK_GAP_MAX 12` / `SUB_CLICK_BLOCK 3` |
| L84–86 | `STATIC_VAR_THRES 200` / `STATIC_CONFIRM_S 60` / `SEDENTARY_WARN_MIN 36000` |

**核心判定式（L323）**：

```c
if(abs(main_acc_z) < TILT_PITCH_THRESHOLD || abs(main_acc_x) > TILT_ROLL_THRESHOLD) return 1;
```

配套的剧烈运动过滤（L320）：

```c
if(acc_total > (int32_t)MOTION_FILTER_THRESH * MOTION_FILTER_THRESH) return 0;
```

稳态确认（L327 `Posture_Steady_Handler`）：`tilt_steady_cnt >= TILT_STEADY_TIME` 才置 `tilt_valid_flag = 1`。

主循环顺序（L614–672）：`Motor_Vib_Update → Key_All_Scan → 读主传感器 → 读副传感器（双击切模式）→ Sedentary_Handler → Posture_Steady_Handler → Score_Update → OLED 降频刷新`。

采样节拍（L674）：`HAL_Delay(50)` → **20 Hz 的来源**。

传感器寄存器（L599–603 写、L625–636 读）：

- 写 **0x10 / 0x11** 各 0x40 → 这是 LSM6DS3 系列的 `CTRL1_XL` / `CTRL2_G`（**不是 MPU6050 的 0x6B**）
- 读 **0x28**（加速度）与 **0x22**（陀螺）各 6 字节，小端拼 int16
- L639：`printf("%d,%d,%d,%d,%d,%d\r\n", ...)`，注释「6轴数据串口输出，供NanoEdge AI训练（严格20Hz等间隔）」

### 0.3 「98.8%」的真实来源

文件：`D:\projectscubemx\NeckMonitor_V1.4\realdata-AI\libneai_project-2026-06-14-14-32_3.zip`（334,250 B，**从未解压进工程**；同文件也存在于 V1.3 与 `2026-6-20work` 目录）。

包内：`metadata.json` 4,948 B / `libneai.a` 47,780 B / `NanoEdgeAI.h` 5,113 B / docs PDF 67,390 B / `emulators/libneai.dll` 139,137 B / `libneai.so` 35,600 B / `nanoedgeai_studio_emulator.py` 33,434 B。

`metadata.json` 关键字段（**注意嵌套层级**，别照抄成平铺的）：

| 字段（真实 JSON 路径） | 值 |
|---|---|
| `algorithm_type` | `on_board_training` |
| `results[0].result_id` | 93 |
| `results[0].combination.type` | `anomaly_detection` |
| `results[0].combination.name` | `IPCA` |
| `results[0].combination.class_names` | `nominal,anomaly` |
| `data.nb_cols` | 6 |
| `data.nb_lines` | `nominal` 298 行 + `anomaly` 267 行（共 565 行） |
| `performance.performance.main_kpi` | **0.9869**（98.69%） |
| `performance.performance.score` | 0.9742 |
| `performance.memory_usage.estimated_ram` | 212（**单位未在 JSON 中标注**；对照 `optimization_info.max_ram: 32000` 按字节计，推断为 KB） |
| `performance.memory_usage.estimated_flash` | 68（同上，推断为 KB） |
| `mcu` | `cortex-m33_stmicroelectronics_stm32u5-series` |
| `mcu_type` / `mcu_family` | `cortex-m33` / `STM32U5 Series` |
| `compilation_flags.float_abi` | `hard` |
| `results[0].combination.params` | `amnestic:4, rank_percentage:12, threshold:0.78, sensitivity:2.0` |
| `results[0].combination.preprocessing_chain` | extract_features(maximum/rms/n95/kurtosis, entropy_bins 20) → pooling(mean, 34%) → absolute |
| `studio_info.studio` / `compilation_date` | `5.1.1` / `2026-06-20T14:59:54` |

> **注意：`metadata.json` 里没有 `toolchain_type` 这个键。** 早先版本写的 `toolchain_type: arm` 是记错了，已删。能证明它是 ARM 目标的是 `mcu` / `mcu_type` 两个字段。

**结论：98.8% 是 NanoEdge AI Studio 在 565 行采集数据上自评的 KPI，不是板上实测准确率，且该库从未被烧进板子。**

### 0.4 关于那份 NanoEdge 工程的归属（已澄清）

同一份 `metadata.json` 的 `user_info` 是：

```
company:   同济大学
first_name: 刘
last_name:  若愚
email:      3042952939@qq.com
```

**这个账号是队友刘若愚（B，负责硬件）的，不是黄嘉楚的。**（2026-11-02 用户确认：刘若愚即本队硬件队友。）

**归属没问题，但技术结论仍然不能用**，原因与账号无关：

1. 该 `libneai.a` 从未被链接进固件（0.1 节证据：ROM 29,244 B vs 库 47,780 B）。
2. `main_kpi: 0.9869` 是 Studio 在 565 行采集数据上的**自评 KPI**，不是板上实测。
3. 它的 `mcu` / `mcu_type` 字段写明是 `cortex-m33` / `STM32U5 Series`，是 ARM 目标的**预编译静态库**，**链不到 RISC-V 的 ESP32-C3**——换板后物理上作废。

处理要求：

- 材料里**不写"已实现 98.8%"**，改写为"团队已完成一轮 NanoEdge 端侧异常检测建模（IPCA，565 样本自评 KPI 98.69%），本赛作品改为云端 AI 架构"——这样是**诚实且加分**的：说明团队做过端侧尝试、知道它的边界、并因此选了更合适的架构。
- **向刘若愚要原始数据**：那 565 行（298 nominal + 267 anomaly）的原始 6 轴 CSV 很可能只在他本机。这是**云端 AI 基线算法最好的初始训练集**，比从头采集省 1–2 周。zip 里只有 metadata，没有原始数据。
- 简历口径仍要改：`D:\实习\交付\职业规划大赛\在线简历填写底稿.md` 原文写「姿态识别模型导出为 C 头文件集成进固件…识别准确率 98.8%」——**这句与实测不符**，已在该文件内标注更正。

### 0.5 这三条事实对方案的影响

不是坏消息，是重新定位：

- 赛题一**创新性占初赛 60%**，"端侧模型重做 + 云端 AI 应用"是**真新增量**，比"我们早就有 98.8%"更容易讲清创新点。
- 但它是**工期风险**：原本以为"模型已经有了"，实际要从零做。所以端侧必须降级为纯信号处理（第 3 节），把 AI 放到云端——那正是赛题一要的落点。
- 旧固件的**采集链路、寄存器图、20 Hz 节拍、阈值思路可以全部复用**，这部分是真的省时间。

---

## 1. 目标与成功标准

### 1.1 目标

2026-11-30 前完成可现场演示的 MVP，按**赛题一（华为云应用创新）**报名第十一届华为 ICT 大赛创新赛，并提交初赛材料。

### 1.2 产品理念：从「通用报警器」到「个人颈椎负荷模型」

本产品不是"超过某个固定角度就报警"的通用提醒器，而是**戴上之后越用越懂你的个性化服务**。完整闭环：

```
佩戴 → 冷启动采集（3–7 天）→ 云端建立个人基线/数据库
     → AI 个性化服务（阈值校准 + 风险分级 + 定制建议）
     → 建议发出 7 天后自动评估效果（effect_pct）→ 反馈进基线，持续迭代
```

三条主张，对应答辩要讲的三个"为什么不是普通计时器"：

| 主张 | 具体做法 | 现有支撑 |
|---|---|---|
| **千人千面** | 低头阈值不拍脑袋：用每个人自己 pitch 分布的分位数生成个人判定线 | 日报已有 `avg_pitch`、`baseline.mean/std`；校准算法待接真机数据后落地（见 3.1 演进路线） |
| **越戴越准** | 个人基线随数据累积滚动更新；建议效果回填进基线，形成闭环 | `daily_stat` 按日沉淀；`effect_pct` 7 天窗口回填已跑通 |
| **端云协同** | 端侧只做轻量判定保底（低功耗），AI 放云端应用层做精细分析与个性化 | 端侧阈值状态机 + 云端统计基线；ModelArts 为可选加分项 |

**关键边界**：个性化只改变"判定结论怎么算"，不改变契约字段。`posture_class` / `risk_level` / `effect_pct` 仍是唯一对外输出，所以端侧、云端都可以随时间换算法（阈值 → 校准 → 模型），**B/C 的代码和冻结契约都不用跟着改**。这是"先冻结、后演进"能同时成立的原因。

### 1.3 成功标准（可验收）

| # | 标准 | 判定方式 |
|---|---|---|
| S1 | 挂脖终端整机体积 ≤ 25×20×10 mm，可连续佩戴 | 卡尺实测 + 实物照片（含参照物） |
| S2 | 端到端：低头 → Web 图表出现 ≤ 10 s | 录屏计时（秒表画面同框） |
| S3 | 连续 72 h 不掉线；断网 30 min 后自动补传 | 设备日志 + IoTDA 消息数对账 |
| S4 | 功耗实测单次充电续航 ≥ 7 天 | 实测电流曲线折算（方法见 11 节） |
| S5 | 华为云上可公网访问的在线系统（IoTDA + ECS + RDS + DCS 全用上） | 浏览器直开 URL，评委可自测 |
| S6 | 全程使用码道 CodeArts 开发并留证，自建 ≥2 个 Skill | 截图 / 录屏 / `.codeartsdoer/skills/` 目录 |
| S7 | 代码与 PPT 完全一致（大赛第⑨条：不符直接取消资格） | 逐数字溯源表（第 13 节） |

---

## 2. 硬件选型

### 2.1 核心决策：一颗芯片干完，不要双 MCU

ESP32-C3 **同时具备 WiFi 802.11b/g/n 和 BLE 5.0**。所以「传感器 + 小板子 + 无线」= ESP32-C3 + IMU 两颗件，比第一版方案（U575 + ESP32）少一颗 MCU、少一路 UART、少一层故障点。

### 2.2 BOM

| 件 | 型号 | 关键参数 | 价格 |
|---|---|---|---|
| 主控 | **Seeed XIAO ESP32-C3** | **21 × 17.8 mm**；RISC-V 160 MHz；400 KB SRAM + 4 MB Flash；WiFi + BLE5.0；**板载锂电池充放电管理**（BAT 3.7 V，380 mA 快充 / 40 mA 涓流，3.3 V 输出标称最大 **500 mA**，同页「电源引脚」段又写可汲 700 mA，**官方 wiki 自相矛盾**，按 500 mA 设计）；官方深睡 44 µA | ¥39–46 |
| 传感器 | **LSM6DS3TR-C 模块** | 与旧项目同系列（旧固件写 0x10/0x11、读 0x28/0x22、地址 0xD6 正是 LSM6DS3 寄存器图）→ **驱动可原样搬**；0.90 mA 高性能模式；4 KB FIFO；支持低功耗 always-on | ¥10–20 |
| 电池 | 3.7 V 300 mAh 软包 | 约 30×20×4 mm | ¥15–25 |
| 分压电阻 ×2 | 200 kΩ（1% 金属膜） | **测电量必需**，见 2.3 | ¥1 |

### 2.3 两个必须提前知道的板级限制（来自 Seeed 官方 wiki）

**限制 1：XIAO ESP32-C3 自己测不了电池电量。**

wiki 原文：「**目前我们无法通过软件帮助你检查剩余电量（因为没有多余的芯片引脚可用）**」。板上 CHG-LED 只指示"正在充电"，不指示电量。

要测电量必须**外接 200 kΩ + 200 kΩ 分压**，把电池正极接到 **A0（GPIO2）**——这会占掉一个 ADC 引脚，且 GPIO2 同时是 strapping pin（见限制 2）。

> **对契约的影响**：`battery` 字段（0–100）**不是"读个寄存器就有"**，而是要做 ADC 采样 + 分压换算 + 锂电曲线查表。W2 之前若没接分压，`battery` 先固定上报 `255`（表示"未测量"），后端按"未知"处理，不要当 0 处理。**这是原方案里被漏掉的一处工作量，已写进风险表 R12。**

**限制 2：启动配置引脚（Strapping Pins）是 GPIO2、GPIO8、GPIO9。**

这三个脚上电瞬间的电平决定启动模式，外接电路拉错会导致**无法上传固件或无法启动**。XIAO 上对应 D0（GPIO2）、D8（GPIO8）、D9（GPIO9）。

- 用 GPIO2 做电池 ADC → 分压电阻不能把该脚在上电时拉死（用高阻 200 kΩ 即安全）
- **不要把 I2C 放在 GPIO8/GPIO9**，用 wiki 给定的 D4=GPIO6(SDA) / D5=GPIO7(SCL)

**XIAO ESP32-C3 官方引脚映射（wiki）**

| 丝印 | GPIO | 备注 |
|---|---|---|
| D0 / A0 | GPIO2 | ADC1；**strapping**；可 RTC 唤醒 |
| D1 / A1 | GPIO3 | ADC1；可 RTC 唤醒 |
| D2 / A2 | GPIO4 | ADC1；可 RTC 唤醒 |
| D3 / A3 | GPIO5 | ADC2（与 WiFi 冲突，**别用**）；可 RTC 唤醒 |
| D4 | GPIO6 | **SDA** |
| D5 | GPIO7 | **SCL** |
| D6 / TX | GPIO21 | 串口 TX |
| D7 / RX | GPIO20 | 串口 RX |
| D8 | GPIO8 | **strapping** |
| D9 | GPIO9 | **strapping** |
| D10 | GPIO10 | 板载 LED |

> **电池供电时板上不会有任何 LED 亮起**（除非程序点亮）——现场演示别靠灯判断设备是否工作，靠 IoTDA 控制台的在线状态。

### 2.4 为什么选 XIAO 而不是 ESP32-C3 SuperMini

SuperMini（22.5 × 18 mm）**没有充电电路、没有电池接口**，必须外挂 TP4056/TP4057 小板——那正好把省下的体积又加回去。XIAO 板载充电是这次体积目标的决定性优势。

### 2.5 体积账

```
XIAO 本体        21 × 17.8 × 3.5 mm
IMU 模块叠背面    约 15 × 12 × 2 mm（焊 4 根线，去排针）
→ 整机          约 21 × 18 × 9 mm
+ 300 mAh 电池    30 × 20 × 4 mm（塞进挂绳仓，不占主板体积）
```

对比旧板：STM32U575 **LQFP64** 单封装本体就 10×10 mm、带引脚约 12×12 mm，还要 OLED + 双传感器 + 马达驱动 + 按键 + 独立 PCB。**新终端体积降到原来的 1/3 以下。**

### 2.6 备选方案

**传感器备选**：LSM6DS3 模块若买不到，换 **MPU6050**（¥5，遍地都是）。但寄存器图不同（0x6B 唤醒 / 0x3B 加速度 / 0x43 陀螺），驱动要重写，约 1 小时，不构成阻塞。

**第二版（stretch，不承诺）**：自画 2 层板，ESP32-C3-MINI-1（13.2 × 16.6 × 2.4 mm）+ LSM6DS3TR-C 裸片 + 电池座，可压到约 25 × 20 mm，且"自研 PCB"是加分项。嘉立创双面板 410 元/m²，90% 订单半天内贴完。

### 2.7 为什么不复用旧 `libneai.a`

它是 `mcu: cortex-m33_stmicroelectronics_stm32u5-series`（`mcu_type: cortex-m33`）的**预编译静态库**，不能链到 RISC-V 的 ESP32-C3。NanoEdge AI Studio 的目标芯片列表只有 ARM Cortex-M 系列。

复用的是：**采集经验、寄存器图、20 Hz 节拍、阈值/稳态判定思路**。

---

## 3. 系统架构与数据流

```
┌──────────────────────── 挂脖终端 ────────────────────────┐
│  LSM6DS3 ──I2C── ESP32-C3                                │
│   · 20 Hz 采样，100 样本滑窗（5 s），FIFO 攒批唤醒        │
│   · 端侧只做信号处理（不是 AI）：                         │
│     pitch/roll 角、静止方差、运动强度、连续低头秒数       │
│   · 事件触发三条件：                                      │
│     ① 连续不良姿态 ≥ 60 s                                 │
│     ② 用户按键 / 打开 Web 同步                            │
│     ③ 每日一次基线                                        │
│   · 深度睡眠为主 → 事件唤醒 → WiFi 重连 →                 │
│     MQTT/TLS(8883) → IoTDA → 回睡                         │
└──────────────────────────┬───────────────────────────────┘
                           │ IoTDA 规则引擎（数据转发 → HTTP 推送）
                           ▼
        ┌──────── 华为云 ECS · FastAPI 应用 ────────┐
        │   公网 EIP:8080，无域名（规避备案）        │
        │  ├── RDS for MySQL  历史事件/日汇总/建议   │
        │  └── DCS for Redis  实时会话/在线/去重     │
        └──────────────────┬────────────────────────┘
                           ▼
        ┌──────── 云端 AI 分析层 · Python ──────────┐
        │  个性化基线（学每个人自己的姿态分布）      │
        │  + 异常判定 + 干预效果归因                 │
        └──────────────────┬────────────────────────┘
                           ▼
        ┌──────── Web 前端 · Vue/React ─────────────┐
        │  个人视图 + 校医/群体视图                  │
        └───────────────────────────────────────────┘
```

### 3.1 关键取舍 1：端侧不做神经网络，AI 放云端

| 理由 | 说明 |
|---|---|
| a | 赛题一硬性要求是"基于已有智能体和 Skills、关联 RDS/Redis、在华为云部署、可在线运行"——AI 的落点在**应用层**，不在端侧 |
| b | 彻底消除跨架构模型移植风险（旧库是 ARM 专用），让"技术路线完全跑通"这条要求真正成立 |
| c | ESP32-C3 @160 MHz 跑 `esp-tflite-micro` 官方组件 v1.4.2 也能跑（ESP-NN 加速后 Person Detection 从 3355 ms 降到 426 ms），但这是**可选加分项**，不进关键路径 |

**AI 演进路线（按成本排序，三个阶段互不推翻）**

| 阶段 | 内容 | 成本 | 触发条件 | 契约影响 |
|---|---|---|---|---|
| **0（已达成）** | 端侧阈值判定 + 云端统计基线（mean/std、风险分级、`effect_pct` 回填） | 已投入 | — | 无 |
| **1（W2–W3）** | **个人基线校准**：用每人自己 pitch 分布的分位数（如 P80）生成个人判定线，替代全局固定阈值；在日报 `evidence` 中体现"个人基线偏离度" | 半天（纯 math，`stats.py` 内新增一个校准函数） | 真机数据入库 ≥ 3 天 | **无**：只改云端"结论怎么算"，输出字段不变 |
| **2（W3，可选加分项）** | **ModelArts 端云协同**：B 真机采原始数据 → 人工标注（低头/正常/摘下）→ ModelArts 自动学习训练 → 部署为 REST 服务 → 后端 `services/ai_review.py` 调用，对端侧判定做二次复核 | 约 1 天（含标注） | 阶段 1 完成 + 有 ≥ 200 条标注数据 | **无**：调用属后端内部实现 |
| **不做** | 端侧部署神经网络 | — | — | 理由：C3 算力/功耗吃紧、B 工期紧、无标注数据，收益最低 |

**纪律**：阶段 0 的阈值不是"废代码"，是 AI 的**回归基准**——任何新算法都要在准确率/误报率上与它对比，否则答辩时无法回答"模型比规则好在哪"。

### 3.2 关键取舍 2：WiFi 直连云，不做手机 App、不做小程序

- 用户已明确"wifi 也可以，只要无线能传数据"。
- **小程序方案必须排除**：微信小程序要求 HTTPS + 已备案域名 + 白名单；备案要 1–20 工作日，未备案域名解析到境内 IP 会被拦 80/443。改用 **EIP:8080 的 H5 页面**，浏览器直开。
- BLE 只作为"配网 + 现场实时看姿态"的 stretch，不进关键路径。

### 3.3 关键取舍 3：双环境

日常本地 Docker 跑 MySQL + Redis（0 成本），连接串走环境变量；只在**材料冻结前 2–3 周和答辩期**开真云资源，并留证（控制台截图 + 账单 + 录屏）。

---

## 4. 冻结契约

> **W1 结束（11/09）后不改。若要改，三方必须同步，并在群里留一条变更记录。**
> 详细版见 `华为ICT创新赛_接口契约.md`。

### 4.1 MQTT 上报（IoTDA 官方规范）

| 项 | 值 |
|---|---|
| Broker | `<实例域名>:1883`（明文调试）/ `:8883`（MQTTS，需预置 CA 证书） |
| ClientID | `{device_id}_0_0_{YYYYMMDDHH}`（UTC 小时；第 3 段 0=不校验时间戳、1=校验） |
| Username | `{device_id}` |
| Password | `hex(hmac_sha256(key=YYYYMMDDHH, msg=device_secret))` —— **64 位小写十六进制字符串，不是 base64** |
| Topic | `$oc/devices/{device_id}/sys/properties/report` |
| QoS | 0 或 1（**不支持 QoS2、不支持 retain**） |

> ⚠️ **Password 两个坑，官方文档自己都没写清楚：**
> 1. **不是 base64，是 hex。** 官方原文：「生成的哈希值通用一个长度为 64 位的十六进制字符串来表示」；`/v5/device-auth` 接口也写 password「取值范围固定长度 64」。Python 正确写法：`hmac.new(ts.encode(), secret.encode(), hashlib.sha256).hexdigest()`。
> 2. **key 和 msg 的顺序是反的。** 官方文字描述写「以时间戳为密钥，对 secret 进行加密」（即 key=时间戳、msg=secret），但同一页又写公式 `Password = hmacsha256("secret", "时间戳")`，两处自相矛盾。**以官方给的数值样例为准**：secret=`12345678`、ts=`2025041401` → 官方期望 `c75150e6cb841417396819e4d2ee4358a416344a03a083e3a8567074ddec820a`，实测 `hmac.new(ts, secret)` 得到该值，`hmac.new(secret, ts)` 得不到。**所以：key=时间戳，msg=secret。**

**IoTDA 平台侧硬限制（本次核对官方文档新增，全部影响设计）**

| 限制 | 官方数值 | 对我们的影响 |
|---|---|---|
| 单条消息内容 | ≤ **64 KB**（[使用限制](https://support.huaweicloud.com/usermanual-iothub/iot_01_0326.html)） | 我们单条 <1 KB，余量极大。注意「1 KB」是**我们自己**的设计约束，不是平台限制 |
| 规则引擎公网转发流量 | ≤ **1 MB/s**，超过后**消息直接丢弃且不报错**（[数据转发流程](https://support.huaweicloud.com/usermanual-iothub/iot_01_0024.html)） | 每分钟最多 1 条，不可能触顶。但**这解释了为什么不能靠高频上报"刷数据"**——超了静默丢，很危险 |
| 转发到 RDS for MySQL | **需标准版或企业版**，基础版不支持 | S0 属标准版，满足 |
| 规则引擎 SQL 语句编辑 | **仅标准版/企业版支持** | S0 满足 |
| QoS | 不支持 QoS2、不支持 retain | 用 QoS1 + 应用层去重（Redis SETNX） |
| MQTTS | 需设备侧预置 CA 证书；明文 1883 无需 | 调试用 1883，正式上 8883 |

**Payload（不上传原始波形）**

```json
{
  "services": [
    {
      "service_id": "posture",
      "properties": {
        "ts": 1730559600,
        "session_id": "a1b2c3d4e5f6",
        "posture_class": 2,
        "bad_duration_s": 95,
        "pitch": -320,
        "roll": 45,
        "motion_var": 180,
        "battery": 87,
        "fw_ver": "0.1.0",
        "trigger": 1,
        "ts_valid": 1
      },
      "event_time": "20261102T143000Z"
    }
  ]
}
```

**字段语义**

| 字段 | 类型 | 说明 |
|---|---|---|
| `ts` | int32 | Unix 秒（本地时间戳，服务端以它为准） |
| `session_id` | string(12) | 佩戴会话，从戴上到摘下 |
| `posture_class` | int8 | 0 正常 / 1 轻度低头 / 2 重度低头 / 3 非佩戴（摘下） |
| `bad_duration_s` | int16 | 本事件累计不良时长（秒） |
| `pitch` | int16 | 俯仰角 × 100（度） |
| `roll` | int16 | 横滚角 × 100（度） |
| `motion_var` | int16 | 5 s 窗口内加速度方差 |
| `battery` | int8 | 电量百分比；**255 = 未测量**（没接分压电阻时，见 2.3） |
| `fw_ver` | string | 固件版本 |
| `trigger` | int8 | 1 阈值触发 / 2 用户同步 / 3 每日基线 / 4 断网补传 |
| `ts_valid` | int8 | 1 已校时 / 0 未校时 |
| `event_time` | string | **IoTDA 官方字段名，下划线**。`yyyyMMddTHHmmssZ`（UTC）；**未校时时不带该字段**（由平台打时间戳）且 `ts_valid=0` |
| `event_time_ms` | string | 可选，毫秒级格式 `yyyy-MM-ddTHH:mm:ss.SSSZ`。我们不用，只记一笔 |

> ⚠️ **`event_time` 必须写在 `services[]` 数组元素里、与 `service_id`/`properties` 同级，不是写进 `properties` 里面。**
>
> ⚠️ **华为云自家两份文档字段名不一致**：[API 参考·设备属性上报](https://support.huaweicloud.com/api-iothub/iot_06_v5_3010.html) 写 `event_time`（下划线，且给出 `event_time_ms`），[最佳实践·数据上报](https://support.huaweicloud.com/bestpractice-iothub/iot_bp_00016.html) 写 `eventTime`（驼峰）。**以 API 参考为准用 `event_time`**——设备侧上报走的是 `properties/report` 接口，该接口的正式参数名是 `event_time`；而平台向下游转发时用的也是 `event_time`（见 [设备属性上报通知](https://support.huaweicloud.com/api-iothub/iot_06_v5_01202.html) 表6）。若联调时发现平台不认，改用驼峰，但只改这一处，别两处都改。

### 4.2 REST API（FastAPI，前缀 `/api/v1`）

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/events` | 备用 HTTP 通道 + 本地联调 mock（字段同上） |
| GET | `/report/daily?user_id&date` | 单日报表 |
| GET | `/report/trend?user_id&days=14` | 趋势 |
| GET | `/advice?user_id` | 当前建议 |
| POST | `/advice/{id}/feedback` | 干预反馈 |
| GET | `/device/{device_id}/status` | 在线状态 / 电量 |
| GET | `/group/overview` | 群体视图（stretch） |

### 4.3 RDS 表结构（MySQL 8.0）

```sql
CREATE TABLE app_user (
  user_id     BIGINT PRIMARY KEY AUTO_INCREMENT,
  open_id     VARCHAR(64) UNIQUE,
  nickname    VARCHAR(64),
  created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE device (
  device_id   VARCHAR(64) PRIMARY KEY,
  user_id     BIGINT,
  fw_ver      VARCHAR(16),
  battery     TINYINT,
  bind_at     DATETIME,
  last_seen   DATETIME,
  KEY idx_user (user_id)
);

CREATE TABLE posture_event (
  id              BIGINT PRIMARY KEY AUTO_INCREMENT,
  device_id       VARCHAR(64),
  user_id         BIGINT,
  ts              INT,
  session_id      CHAR(32),
  posture_class   TINYINT,
  bad_duration_s  INT,
  pitch           SMALLINT,
  roll            SMALLINT,
  motion_var      INT,
  battery         TINYINT,
  fw_ver          VARCHAR(16),
  trigger_type    TINYINT,
  KEY idx_user_ts (user_id, ts)
);

CREATE TABLE daily_stat (
  id           BIGINT PRIMARY KEY AUTO_INCREMENT,
  user_id      BIGINT,
  stat_date    DATE,
  bad_total_s  INT,
  session_cnt  INT,
  worst_hour   TINYINT,
  risk_level   TINYINT,
  UNIQUE KEY uk_user_date (user_id, stat_date)
);

CREATE TABLE advice (
  id                BIGINT PRIMARY KEY AUTO_INCREMENT,
  user_id           BIGINT,
  issued_at         DATETIME,
  advice_type       VARCHAR(32),
  content           TEXT,
  baseline_json     JSON,
  eval_window_days  TINYINT DEFAULT 7,
  effect_pct        DECIMAL(5,2),
  evaluated_at      DATETIME
);
```

> 注：`trigger` 是 MySQL 保留字，表字段改用 `trigger_type`，MQTT payload 里仍叫 `trigger`，由后端映射。

### 4.4 Redis 键设计（DCS）

| Key | 类型 | TTL | 作用 |
|---|---|---|---|
| `dev:online:{device_id}` | String | 300 s | 在线状态，过期即离线 |
| `sess:cur:{device_id}` | String | 6 h | 当前会话累计不良秒数（`INCRBY`，避免每 5 s 写库） |
| `dedup:evt:{device_id}:{ts}` | String | 600 s | `SETNX` 去重（QoS1 会重投） |
| `queue:events` | List | — | 写库失败缓冲，后台 worker 消费 |
| `cache:report:daily:{user_id}:{date}` | String | 300 s | 报表缓存 |

---

## 5. 分工

> 组队硬规则：**3 名学生 + 1 位指导教师，须来自同一所高校，报名截止后不得更换指导教师和参赛队员。**

| 角色 | 人 | 负责范围 | 每周投入 |
|---|---|---|---|
| **A** | 黄嘉楚 | 云端应用（FastAPI + RDS + Redis + 云端 AI 分析）、IoTDA 配置、码道 CodeArts 开发与留证、自建 Skill、端到端集成、初赛材料主笔 | 8–12 h |
| **B** | **刘若愚**（嵌入式老队友） | 新终端硬件（XIAO + IMU + 电池 + 外壳）、驱动移植、MQTT/TLS 上报、功耗实测、现场演示稳定性；**并移交旧挂脖项目的 565 行原始采集数据与全部硬件资料** | 8–10 h |
| **C** | 前端队友（会 Vue/React） | Web 双视图（Vue/React + ECharts）、交互、演示视频剪辑、PPT 视觉 | 6–8 h |
| **D** | 指导教师 | 报名系统填报、校内加码条款确认、华为云代金券/资源对接、赛题口径答疑 | — |

> **B 是刘若愚，也就是旧挂脖项目里那套 NanoEdge 工程（`metadata.json` 中 `user_info: 刘/若愚`）的所有者。** 这意味着旧项目资产在同一队内，归属没有跨人问题；但**技术结论依然不能迁移**（ARM 预编译库 + 自评 KPI，见 0.1–0.4）。他手上最有价值的不是那个 `.a`，而是**采集原始数据的脚本与 565 行 6 轴 CSV**。

### 5.1 并行解耦（关键）

**B 立刻自己买一套同款硬件**（XIAO + LSM6DS3，约 ¥60），不要等 A 寄——省掉物流等待。A 手上那套留作集成与演示机。

三方在 W1 结束前只共享第 4 节的契约，各自对着契约开发，**W3 才合体**。

**B 的固件开发不要依赖 A 的云端就绪**：先用 `mosquitto_pub` / MQTT.fx 对着真 IoTDA 打通，再用 Python `paho-mqtt` 模拟设备给 A 做后端联调。

### 5.2 向 B 索要的旧项目资料（W1 就要，别拖）

| 资料 | 为什么需要 | 拿不到的影响 |
|---|---|---|
| **565 行 6 轴原始 CSV**（298 nominal + 267 anomaly） | 直接作为云端 AI 个性化基线算法的初始训练/验证集 | 要重新采集，多花 1–2 周 |
| 采集脚本（严格 20 Hz 等间隔的那个） | 新终端沿用同一采样节拍，保证特征可比 | 需重写 |
| NanoEdge Studio 的 IPCA 参数导出（`threshold 0.78` / `sensitivity 2.0` / `rank_percentage 12`） | 作为云端异常检测的阈值初值参考 | 需从零调参 |
| 旧 PCB 原理图与 BOM（`D:\lceda-data\online_projects_backup\NeckMonitor ...\sch\Sheet_1.json`） | 第二版自研板直接改，不用从零画 | 影响 stretch 目标 |
| 外壳/佩戴方式的实物经验 | 新终端 21×18×9 mm 的装配方案 | 需重新试 |

### 5.3 交接物

| 从 | 到 | 交接物 | 时间 |
|---|---|---|---|
| A | B/C | 第 4 节契约文档 + IoTDA 设备三元组（device_id / secret / 域名） | W1 末 |
| B | A | 真设备上报成功截图（IoTDA 控制台消息跟踪） | W2 末 |
| A | C | 可用的 REST 接口 + Swagger 文档 URL | W2 末 |
| C | A | 前端页面可访问 URL | W3 末 |
| 全员 | A | 各模块验收数据（供溯源表） | W4 末 |

---

## 6. DDL 表

> 今天 2026-11-02（**周一**）。报名截止 **2026-11-30 23:59（周一）**。初赛材料提交截止 **2026-12-15 18:00**（2026-12-01 用户口述更正，替代原按第十届倒排的 12-07）。

| 周 | 日期 | A（你） | B（刘若愚） | C（前端） | 里程碑门禁 |
|---|---|---|---|---|---|
| **W1** | 11/03（周二）–11/09（周一） | 注册华为云、开 IoTDA S0 免费单元、建产品/物模型/设备；写第 4 节契约文档；码道 IDE 装上并留首条开发录屏 | **交付旧项目 565 行 6 轴 CSV + 采集脚本 + NanoEdge IPCA 参数导出**；下单 XIAO+IMU+电池+200 kΩ 电阻；ESP-IDF 环境跑通点灯；I2C 读通 6 轴（搬旧驱动 0x10/0x11 → 0x28/0x22） | Vue 脚手架 + 静态双视图原型（假数据） | **G1：11/09（周一）报名提交完成**；契约冻结 |
| **W2** | 11/10（周二）–11/16（周一） | FastAPI 骨架 + RDS/DCS 本地 Docker；`/events` 落库；云端 AI 基线算法 v0（**优先用 B 给的真数据**，不足再 pandas 补模拟） | 20 Hz 采样 + 5 s 滑窗 + 特征提取 + 深度睡眠；**焊 200 kΩ 分压接 A0 打通电量测量**；MQTT/TLS 打通 IoTDA 并上报成功 | 接真 API，个人视图出图（日/周趋势） | **G2：11/16（周一）真设备数据进 IoTDA** |
| **W3** | 11/17（周二）–11/23（周一） | IoTDA 规则引擎 → HTTP 推送到 ECS；事件去重 + 会话累计 + 写库队列；风险分级与建议生成 | 功耗优化（FIFO 攒批唤醒）、断网环形缓冲补传、外壳/挂绳、连续 72 h 挂机测试 | 群体视图 + 移动端适配；演示脚本初稿 | **G3：11/23（周一）端到端 ≤10 s 跑通** |
| **W4** | 11/24（周二）–11/30（周一） | 华为云正式部署（ECS+RDS+DCS 全真资源）+ 留证；技术文档初稿；自建 2 个 Skill 定稿 | 最终固件冻结 + 功耗/续航实测数据表 + 三套备用电池 | 演示视频（3–5 min）初剪；PPT 视觉 | **G4：11/30（周一）报名截止 + 系统公网可访问** |
| **W5** | 12/01（周二）–12/15（周二） | 初赛材料定稿（技术文档/代码/视频）、逐数字溯源表、Gitee 开源准备 | 演示稳定性复盘、故障应急预案 | 视频终剪、PPT 定稿 | **G5：12/15（周二）18:00 初赛材料提交** |

### 6.1 每日节奏建议

- **A**：每天 1–1.5 h 固定时段（建议 21:00–22:30），不要碎片化。
- **B**：每周两次集中 4 h（硬件调试不适合碎片化）。
- **C**：周末集中 6 h。

### 6.2 关键路径

```
报名(W1) → IoTDA设备可用(W1) → B真机上报(W2) → A后端收数(W2)
   → 规则引擎打通(W3) → 端到端联调(W3) → 上云+材料(W4) → 提交(W5)
```

**唯一真正的阻塞点是 W1 的报名填报**——老师已应承，剩下的是把系统里的必填项填完提交，W1 内必须闭环。

> **G1 状态更新（2026-11-08）**：用户已确认报名提交完成。后续阻塞点转移到"契约 v1.4 终版（含文档补齐）+ 上云"。

### 6.3 后续开发计划表（2026-11-09 起，按依赖排序）

| # | 任务 | 负责人 | 前置依赖 | 完成判定 |
|---|---|---|---|---|
| P0-1 | **契约 v1.4 终版**（文档补齐已并入 v1.4，**无行为变更**）：§2.2 接收顺序与实现对齐、§3.7 群体视图响应结构、§1.4 字段语义（pitch 符号 / battery=255 / ts_valid 不落库）、§5 会话重置与降级、§3 错误码表 | A | 无 | §8 已记入 v1.4；此后**只许加字段、禁止改字段/语义** |
| P0-2 | **v1.4 群通知** @B @C | A | P0-1 | 群里发出；B 回执 4 个上报语义；C 回执 3 行参数已改（一并告知群体接口样例、battery=255 渲染） |
| P1-1 | 本机两档测试复跑 + 本轮代码 git commit | A | 无 | `smoke 23/23`、`contract 150/150`（两档）；commit 完成 |
| P1-2 | 前端三行参数 `user_id`→`device_id`，演示设备改查 `sim-001` | C（A 可代改） | P0-2 | 页面出 14 天真实曲线 |
| P2-1 | **ECS 开通**：华东·上海一（与 IoTDA 同地域）、Ubuntu 22.04、2 vCPU/4 GB、安全组放 22+8080、绑定 EIP | A | 无 | SSH 可达，`curl :8080` 可通 |
| P2-2 | ECS 环境：Python + MySQL 8 + Redis，拉代码、写 `.env`、uvicorn 起服务 | A | P2-1 | 公网 `http://<EIP>:8080/docs` 可打开 |
| P2-3 | **IoTDA 规则引擎 → HTTP 推送** `http://<EIP>:8080/api/v1/iotda/push`，真机 neck-001 数据进云端 | A（dsh 配控制台） | P2-2 + B 真机已连 | G2：真设备数据入库（查 DB 行数，不认控制台） |
| P2-4 | 看真机 pitch 分布 → 定个性化校准参数（AI 阶段 1） | A | P2-3 数据 ≥ 1 天 | 日报出现"个人基线偏离度"，两档测试仍绿 |
| P3-1 | 端到端 ≤ 10 s、群体视图、移动端适配 | A/C | P2-3 | G3 录屏计时 |
| P3-2 | AI 阶段 2（ModelArts 端云协同，可选加分项） | A | P2-4 + ≥200 条标注 | 复核接口可调用，答辩可演示 |
| P3-3 | 72 h 挂机 + 功耗实测联调 | B | B 固件就绪 | G3/G4 数据表 |
| P4-1 | RDS + DCS 全真替换本机 MySQL/Redis（照契约 §4 v1.4 DDL 建表） | A | P2-3 | 切 `.env` 后两档 `--real` 指向 RDS 仍绿 |
| P4-2 | 技术文档 + 逐数字溯源表 + 2 个 Skill 定稿 + PPT/视频 | A/B/C | P3 | G4：11/30 报名截止 + 公网可访问 |
| P5 | 初赛材料提交（技术文档/代码/视频） | A/B/C | P4 | G5：12/15 18:00 |

**关键路径（更新）**：`P0-1 → P0-2 → P1 → P2-1 → P2-2 → P2-3(G2) → P3-1(G3) → P4-2(G4)`。
**AI 不在关键路径上**：阶段 1 可穿插在 P2-4，阶段 2 属于加分项；两者都不阻塞上云与演示。

---

## 7. 码道 CodeArts 与自建 Skill

### 7.1 官方要求原文

> 必须使用【华为云码道】CodeArts 代码智能体进行开发；基于已有智能体和 Skills，关联 RDS、Redis 等华为云服务；完成应用在华为云上的部署，确保作品可在线运行。

（来源：华为 ICT 学院公众号转载，2026-10-02，https://www.10100.com/article/152896034）

### 7.2 做法

**① 开发工具**

码道 IDE（免费个人体验版，1 个月自动续期，0 元）或码道 VS Code 插件。**全程录屏 + Git 提交记录**，作为"确实用了"的证据。

**② 自建 Skill**

项目级路径 `./.codeartsdoer/skills/`，每个 Skill 一个目录，内含 `SKILL.md`（带 YAML frontmatter 的 `name` + `description`），可选 `scripts/`、`references/`、`assets/`。

建议建三个：

| Skill 名 | 内容 | 作用 |
|---|---|---|
| `iotda-mqtt-esp32` | IoTDA 鉴权算法、ClientID 格式、topic、payload schema | 让智能体按规范生成固件上报代码 |
| `posture-feature-spec` | 端侧特征定义与上报 JSON schema | 保证 A/B/C 三方字段一致 |
| `prelim-doc-template` | 初赛技术文档结构 + 措辞红线（禁止"已实现/已跑通/样机已完成"式虚写） | 材料一致性 |

**③ 材料里的表述**

明确写"开发过程使用码道智能体 + 自建 Skill 完成 X/Y/Z 模块"，并附 Skill 目录截图。这样"基于已有智能体和 Skills"这一条被**双向覆盖**（既用了内置智能体，也有自建 Skill）。

### 7.3 已知的机制边界（写材料时不要踩）

- 码道的内置智能体（智能体 / AgentTeam / 智能问答）是**面向编程开发**的，不是"你的应用里的 AI"。赛题一说的"智能体和 Skills"指的是**开发过程**，不是**产品功能**。
- `AgentTeam` **仅支持在码道 Agent Space 中使用**，本地 IDE 没有。
- 自定义智能体的 MCP 工具**仅项目级可配**，最多 80 个，建议同时启用 ≤8 个（3 个最优）；关联技能建议 ≤20 个。

---

## 8. 风险表

| # | 风险 | 影响 | 对策 |
|---|---|---|---|
| R1 | 旧端侧 AI 从未集成，必须重做 | 高 | 端侧降级为纯信号处理，AI 放云端；端侧模型列为 stretch，**有 kill-switch：W3 未通即砍** |
| R2 | 演示现场 WiFi 不可用 | 高 | 设备支持多 SSID 轮询 + 手机热点兜底；预录演示视频双保险 |
| R3 | A 每周仅 8–12 h，且另有 U5-Sentinel 10 h/周 + 雅思 | 高 | 群体视图可降级为单页表格；A 只做云端，固件全交 B，**绝不分心** |
| R4 | 无域名/无备案 | 中 | EIP:8080 直连；小程序方案直接排除（已定） |
| R5 | 赛题一"基于已有智能体和 Skills"措辞歧义 | 中 | 用码道开发 + 自建 Skill 双向覆盖（第 7 节） |
| R6 | 第⑨条"代码与 PPT 不符直接取消资格" | 高 | 建立逐数字溯源表，每个 PPT 数字都能指到日志/截图/DB 行 |
| R7 | 报名材料填写（非"老师是否答应"——老师已应承，仅剩系统填报动作） | 高 | 组队与指导教师报名后不可更换，W1 内必须完成提交并截图留证 |
| R8 | ESP32-C3 深睡 IO 配置坑 | 中 | 官方定义：**RTC GPIO = GPIO0–5，数字 GPIO = GPIO6–21**（[ESP-IDF 睡眠模式文档](https://docs.espressif.com/projects/esp-idf/zh_CN/stable/esp32c3/api-reference/system/sleep_modes.html)）。deep sleep 下数字 GPIO 本就高阻态；`gpio_deep_sleep_hold_en()` 只对 RTC GPIO 生效。**注意：早先版本写的「GPIO10 调 hold 会漏电、41.6 µA→461 µA」查无出处，已删除。** B 的必检项改为：实测深睡电流，对照官方 44 µA；若偏高，逐个排查 RTC GPIO0–5 与传感器 I2C 上拉的静态漏电 |
| R9 | 成本超预算 | 低 | 本地 Docker 开发，材料冻结前 2 周才开真云；硬件 ¥100 以内 |
| R10 | 旧 NanoEdge 工程的技术结论不可迁移 | 中 | 归属已澄清（队友刘若愚账号）；但 `libneai.a` 是 ARM 预编译库，换 RISC-V 后作废。材料改写为"团队做过端侧尝试并据此选云端架构"，同时向 B 索要 565 行原始 CSV 作云端 AI 初始训练集 |
| R11 | 赛事赛道互斥 | — | **已确认无误**（用户 2026-11-02：赛道都是对的）。三人只报创新赛赛题一 |
| R12 | **XIAO ESP32-C3 无法软件读电量** | 中 | Seeed 官方 wiki 明文：「目前我们无法通过软件帮助你检查剩余电量（因为没有多余的芯片引脚可用）」。板上 CHG-LED 只表示"充电中"。**对策**：外接 200 kΩ+200 kΩ 分压到 A0（GPIO2）做 ADC 采样；W2 之前没焊则 `battery` 固定报 255（未测量），后端按"未知"处理。W2 把"焊分压打通电量"列为 B 的必交项（见 6 节 DDL） |

### 8.1 成本预算

| 项 | 金额 | 说明 |
|---|---|---|
| 硬件 | ¥70–100 | XIAO ×2 + IMU ×2 + 电池 + 线材 + 外壳 + 200 kΩ 电阻 |
| IoTDA 标准版 S0 | ¥0 | 默认赠送免费单元：1000 在线设备 / 每日 1 万条消息 / 上下行 10 TPS |
| 码道 CodeArts 体验版 | ¥0 | 免费，1 个月自动续期 |
| ECS | ¥100–300/月 | 云耀或共享型，按需 |
| RDS for MySQL | ¥200–400/月 | 2 核 4G 单机包月约 ¥282.5（**第三方估算站，非官方定价页**） |
| DCS for Redis | ¥50–150/月 | **官方定价未取到，需控制台核价** |
| **合计** | **¥450–1000** | 华为云代金券抵扣后自付约 **¥200–600** |

---

## 9. 合规切分

> 回应"旧项目能不能用"。必须原样写进技术文档。

| 类别 | 内容 |
|---|---|
| **可复用** | 6 轴采集经验、阈值/稳态判定思路、PCB 设计能力（若做第二版）、竞赛答辩经验、LSM6DS3 驱动寄存器图 |
| **不可复用** | 第九届嵌入式竞赛的方案书、PPT、演示视频（第⑨条红线）；`libneai.a`（ARM 专用，架构不兼容，且是自评 KPI 非实测） |
| **必须新增（本赛作品）** | 云端 AI 应用层（个性化基线 + 干预归因）、事件触发上传链路（WiFi + MQTT/TLS + IoTDA）、RDS/Redis 数据层、华为云部署、Web 双视图、码道 CodeArts 开发 + 自建 Skill |

### 9.1 大赛相关条款原文

| 条款 | 原文 |
|---|---|
| 参赛方式 | 「采用初赛/中国总决赛/全球总决赛三级赛制，参赛队伍需要提交**相关技术文档、代码文件和演示视频**等相关材料，并在中国总决赛和全球总决赛参与现场演示答辩」 |
| 组队 | 「每支参赛队伍（除挑战赛及教学赛外）均由**不超过三名学生和一位指导老师**组成…**每名参赛选手只能参加一个赛道**。往届全球总决赛特等奖选手可以再次参赛，但必须报选不同赛道。」 |
| 知识产权 | 「所有作品的**知识产权归参赛者所有**，参赛者同意无偿提供并授予大赛组委会…复制、发行、展览、教学培训、放映、网络传播等权利。」 |
| 开源 | **入围中国区总决赛及全球总决赛的作品，需开源至 Gitee、GitHub 等社区** |
| 红线 | 「**严禁代码与 PPT 不符，否则直接取消资格**」 |

### 9.2 评分权重

- **创新性：初赛占 60%，中国区总决赛和全球总决赛占 40%**
- 三大赛题**独立评审、独立晋级名额**；赛题一为开放型赛道，场景不限
- 官方备赛建议：算法/模型 1 人 + 工程部署 1 人 + 产品文档与演示 1 人；**倒排工期力争 11 月底前完成 MVP**

---

## 10. 边界情况与失败模式

| 场景 | 预期行为 |
|---|---|
| WiFi 连不上 | 事件写入 RTC 内存环形缓冲（8 KB 可存约 200 条），下次连上以 `trigger=4` 补传 |
| MQTT 断连 | 指数退避重连 1→2→4→8 s，上限 60 s |
| 设备时间不准 | 连上 WiFi 后 SNTP 校时；未校时则不带 `event_time`、置 `ts_valid=0` |
| 设备被摘下 | 静止方差 + 姿态恒定 → `posture_class=3`，不累计不良时长 |
| 重复上报 | Redis `SETNX dedup:evt:*` 丢弃 |
| 数据库写失败 | 事件进 `queue:events` List，后台 worker 重试 |
| 传感器 I2C 无响应 | 重试 3 次 → 软复位传感器 → 仍失败则上报 `posture_class=3` 并置故障标志 |
| 电池低于 10% | 降采样到 5 Hz，只保留阈值触发事件 |
| 演示现场无网 | 手机热点；预录视频兜底 |

---

## 11. 验收与测试

### 11.1 B（固件）

| 项 | 标准 |
|---|---|
| 稳定性 | 连续 72 h 不掉线，IoTDA 消息数与设备日志条数对得上 |
| 功耗 | 实测电流曲线。有 Otii 用 Otii；无则 INA219 / USB 电流表 + 30 min 窗口折算 |
| 补传 | 断网 30 min 后恢复，自动补传 N 条且**无重复**（用 Redis 去重计数验证） |

### 11.2 A（云端）

| 项 | 标准 |
|---|---|
| 写入 | 1000 条事件批量写入 < 5 s |
| 文档 | ER 图 + 表结构说明 |
| 去重 | Redis 去重命中率可观测 |
| AI | 在 14 天模拟数据上输出基线与风险分级，且能对"给建议 → 之后 7 天改善幅度"算出 `effect_pct` |

### 11.3 C（前端）

| 项 | 标准 |
|---|---|
| 兼容 | Chrome / Edge / 手机浏览器三端可用 |
| 性能 | 图表首屏 < 2 s |

### 11.4 集成

| 项 | 标准 |
|---|---|
| 端到端 | 低头 → Web 图表 ≤ 10 s（录屏计时） |
| 一致性 | PPT 每个数字可溯源到日志/截图/DB 行 |

---

## 12. 假设与未决项

> 这些**没确认**，不要当已知用。

| # | 项 | 状态 | 谁去确认 |
|---|---|---|---|
| 1 | 能买到 XIAO ESP32-C3（¥39–46）与 LSM6DS3 模块（¥10–20） | 淘宝在售，未下单 | B |
| 2 | ~~指导教师是否答应~~ | ✅ **已确认应承**（2026-11-02）。用户明确"先别管老师"，此项 A 不再跟踪 | — |
| 3 | 同济校内是否有比大赛更严的知识产权加码条款 | **未确认** | D（A 不管） |
| 4 | 华为云代金券额度与到账时间 | **未确认**（官方口径：报名成功后发放代金券/成长积分 + 赋能课程） | A |
| 5 | RDS / DCS 实际价格 | **未从官方定价页取到**（现有数字来自第三方估算站） | A 控制台核价 |
| 6 | 初赛材料模板与分项分值表 | **无法机取**（官网 SPA；北工大附件 2 xlsx 下载被 403 拦截） | D（A 不管） |
| 7 | ~~NanoEdge 工程归属~~ | ✅ **已澄清**：队友刘若愚的账号，同队成员，归属无争议 | — |
| 8 | 那 565 行原始 6 轴采集数据（298 nominal + 267 anomaly）在哪 | **未拿到**，zip 内只有 metadata 与库文件 | A 向 B 索要 |

### 12.1 已确认的校内通道

《同济大学本科生学科竞赛目录（2026 版）》PDF（https://ghc.tongji.edu.cn/__local/6/44/4F/BC7220220700B3281CCE6799E4B_0205F811_3CFEB.pdf ，19 页）：

| 竞赛编号 | 名称 | 级别 | 等级 | 责任学院 | 责任教师 |
|---|---|---|---|---|---|
| **2026014** | **华为 ICT 大赛** | 国际级、国家级、省部级 | **A** | 电子与信息工程学院 | **任浩琪(05035)** |
| 2026015 | 全国大学生电子设计竞赛 | — | A | — | 蒋磊(03168) |
| 2026012 | 大学生新一代信息通信科技大赛 | — | A | — | 任浩琪(05035) |

→ 学校认这个赛（A 级），且有明确学院责任教师可问校内通道/加码条款。

另：同济 2024 年 9 月与华为共建「领先级华为 ICT 学院」（https://www.huawei.com/cn/huaweitech/publication/202501/tongji-hangji-team-shines-huawei-ict-competition ）。

### 12.2 赛程时间

| 节点 | 时间 |
|---|---|
| 报名截止（创新赛/编程赛） | **2026-11-30 23:59** |
| 初赛（线上提交材料） | 2026 年 12 月 |
| 中国区总决赛 | 待官方通知 |
| 全球总决赛 | 待官方通知 |

来源：上海师大通知 https://xxjd.shnu.edu.cn/18/c3/c27065a858307/page.htm （2026-10-10）；大连理工通知 https://chuangxin.dlut.edu.cn/info/1020/16867.htm （2026-09-11）。

---

## 13. 逐数字溯源表模板

> 用途：应对第⑨条"代码与 PPT 不符直接取消资格"。**PPT 上出现的每一个数字，都要能在右列找到出处。**

| PPT 页 | 数字/结论 | 出处类型 | 具体位置 | 采集时间 | 采集人 |
|---|---|---|---|---|---|
| P3 | 终端体积 21×18×9 mm | 照片 | `证据/卡尺_整机.jpg` | 11/28 | B |
| P5 | 端到端延迟 6.2 s | 录屏 | `证据/端到端_低头到出图.mp4` 00:42 | 11/27 | A |
| P6 | 续航 9 天 | 电流曲线 | `证据/功耗_30min.csv` + 折算表 | 11/28 | B |
| P8 | 72 h 在线率 100% | 平台截图 | IoTDA 设备在线记录截图 | 11/26 | B |
| P9 | 准确率 XX% | 混淆矩阵 | `证据/confusion_matrix.png` + 测试集说明 | 11/25 | A |
| … | … | … | … | … | … |

**填写规则**

1. 采集时间必须早于材料定稿日。
2. 每条证据文件统一放 `证据/` 目录，文件名用中文、无空格。
3. 拿不到证据的数字，**从 PPT 里删掉**，不要估。
4. 禁止出现"已实现/已跑通/样机已完成"这类未验证的完成态表述。

---

## 14. 报名检查清单

> W1 必须全部打勾。**标 [D] 的由指导教师处理，A 不用管**（用户 2026-11-02：老师那边先不操心）。

- [ ] 三人 + 指导教师**均已注册**华为人才在线账号
- [ ] 三人的学校信息一致（同济大学）
- [x] 三人**均未报其他赛道** —— ✅ 已确认（2026-11-02 用户口述）
- [x] 指导教师已答应参赛 —— ✅ 已确认（2026-11-02 用户口述）
- [ ] [D] 指导教师完成系统内确认（赛事硬规则：报名截止后不得更换指导教师）
- [ ] 赛道选择：**创新赛 → 赛题一（华为云应用创新）**
- [ ] 队伍名称、作品名称确定（作品名建议含"云边协同"与"姿态"关键词）
- [ ] 报名信息提交成功并截图留证（`compId=85132021`）
- [ ] [D] 向责任教师 **任浩琪(05035)** 确认校内加码条款
- [ ] [D] 确认初赛材料模板与提交入口
- [ ] 已确认华为云代金券发放方式与到账时间
- [ ] 已向刘若愚（B）索要旧项目资料包（见 5.2）

---

## 附录 A：旧项目关键文件索引

> 全部在本机（A 的工作站上）。B（刘若愚）那边可能还有原始采集数据与脚本，见 5.2。

| 用途 | 路径 |
|---|---|
| 旧固件主文件 | `D:\projectscubemx\NeckMonitor_V1.4\NeckMonitor_V1.2_AIchuanko\Core\Src\main.c`（764 行，GBK） |
| 旧固件 map（体积证据） | `D:\projectscubemx\NeckMonitor_V1.4\NeckMonitor_V1.2_AIchuanko\MDK-ARM\NeckMonitor\NeckMonitor.map`（497,575 B） |
| CubeMX 工程配置 | `D:\projectscubemx\NeckMonitor_V1.4\NeckMonitor_V1.2_AIchuanko\NeckMonitor.ioc`（`Mcu.Name=STM32U575RITx`，`Mcu.Package=LQFP64`） |
| NanoEdge 工程包 | `D:\projectscubemx\NeckMonitor_V1.4\realdata-AI\libneai_project-2026-06-14-14-32_3.zip`（334,250 B，未解压；`user_info` 为刘若愚） |
| 旧 PCB 工程 | `D:\lceda-data\online_projects_backup\NeckMonitor a93c961ba58b4a30b62bda87e85529c3\pcb\PCB_NeckMonitor_2.json`（235,798 B） |
| 旧原理图 | 同上目录 `sch\Sheet_1.json`（52,217 B） |
| 简历口径（已修正） | `D:\实习\交付\职业规划大赛\在线简历填写底稿.md` |
| 旧版本目录全集 | `D:\projectscubemx\` 下：NeckMonitor、NeckMonitor_、NeckMonitor_V1.3、NeckMonitor_V1.4、2026-6-20work、TEST1、TEST2、oled、exercise、LED |

## 附录 B：本轮自检记录（2026-11-02）

> 触发：用户要求「对生成的材料自检一轮，着重验证可行性和来源」。以下每条都重新查了官方来源或实测核对，**不是凭印象改的**。

### B.1 已修正（有确凿证据）

| # | 原表述 | 修正后 | 证据 |
|---|---|---|---|
| 1 | 逐日星期：11/03 周一 … 11/09 周日 | 11/03 **周二** … 11/09 **周一** | PowerShell 逐日实测。2026-11-02 是周一，11/09 是周一。**原表全部错位一天** |
| 2 | `toolchain_type: arm` | 删；改引 `mcu: cortex-m33_stmicroelectronics_stm32u5-series` / `mcu_type: cortex-m33` | 解压 zip 逐键核对，**metadata.json 里不存在 `toolchain_type` 这个键** |
| 3 | 深睡「41.6 µA → 461 µA」「GPIO10 调 hold 会漏电」 | 删；改官方口径 RTC GPIO=0–5 / 数字 GPIO=6–21，hold 只作用于 RTC GPIO；功耗以实测对照官方 44 µA | [ESP-IDF 睡眠模式文档](https://docs.espressif.com/projects/esp-idf/zh_CN/stable/esp32c3/api-reference/system/sleep_modes.html)。41.6/461 两数字 Bing/DDG/Exa 多轮检索 + Seeed 低功耗 PDF 全文（2795 字符）**均无出处** |
| 4 | 3.3 V 输出 700 mA | 按 **500 mA** 设计，并注明 wiki 自相矛盾 | [Seeed wiki](https://wiki.seeedstudio.com/cn/XIAO_ESP32C3_Getting_Started/) 规格表写「最大 3.3V 输出电流 500mA」，同页「电源引脚」段又写可汲 700mA |
| 5 | 电量直接读 | 板上测不了，须 200 kΩ+200 kΩ 分压到 A0；未焊时 `battery=255` | wiki 原文：「目前我们无法通过软件帮助你检查剩余电量（因为没有多余的芯片引脚可用）」 |
| 6 | `base64(hmacsha256(...))` | **`hex(hmac_sha256(key=YYYYMMDDHH, msg=device_secret))`** | 官方：「生成的哈希值通用一个长度为 64 位的十六进制字符串来表示」；[`/v5/device-auth`](https://support.huaweicloud.com/api-iothub/iot_06_v5_7008.html) 规定 password 长度固定 64。**Python 实测官方样例**：secret=12345678/ts=2025041401 → `hmac.new(ts, secret).hexdigest()` = 官方期望值 `c75150e6...820a`；`hmac.new(secret, ts)` 得 `75e72627...6c36` 不符 |
| 7 | `eventTime`（驼峰） | **`event_time`**（下划线） | [API 参考·设备属性上报](https://support.huaweicloud.com/api-iothub/iot_06_v5_3010.html) 表 2 字段名 `event_time`（另有可选 `event_time_ms`）；[设备属性上报通知](https://support.huaweicloud.com/api-iothub/iot_06_v5_01202.html) 表 6 也是 `event_time`。华为云最佳实践页写驼峰，**两份官方文档打架**，以 API 参考为准 |
| 8 | 单条 payload ≤ 1 KB（当作平台限制） | 平台限制是 **64 KB**；1 KB 是我们自己的设计约束 | [使用限制](https://support.huaweicloud.com/usermanual-iothub/iot_01_0326.html)：「单个消息内容不大于 64KB」 |

### B.2 本轮新增的关键限制（原方案漏了）

| 限制 | 官方数值 | 影响 |
|---|---|---|
| 规则引擎公网转发 | ≤ **1 MB/s**，超限**静默丢弃不报错** | 禁止靠高频上报刷数据；我们每分钟 1 条，安全 |
| 转发 RDS for MySQL | 需**标准版**及以上 | S0 属标准版，满足；若误开基础版会直接不可用 |
| 规则引擎 SQL 编辑 | 仅**标准版/企业版** | S0 满足 |
| MQTTS | 需设备侧预置 CA 证书 | 调试 1883、正式 8883，B 要预留证书烧写空间 |

### B.3 已核验无误（无需改）

- 附录 A 的 7 个本机路径**全部存在**，文件大小与文档一致（`Test-Path` 逐个验证）
- `main.c` 全部引用行号逐条核对（GBK 936 解码，764 行）：L12–22 include、L30–33 马达、L36–38 档位、L42–44 模式、L49–53 阈值、L58–63 按键、L69–75 I2C 地址、L78–81 副传感器、L84–86 久坐、**L320/L323 判定式**、L327 稳态、L599–603 写寄存器 0x10/0x11、L625–636 读 0x28/0x22、L639 printf、L674 `HAL_Delay(50)` → 20 Hz，**全部正确**
- `NeckMonitor.map` 第 4614–4616 行 `Total RO 29224 / RW 2784 / ROM 29244` 与文档一致；11 个 AI 相关符号（neai/NanoEdge/IPCA/arm_math/arm_rfft/cmsf_dsp…）命中数**全为 0**
- zip 内 7 个文件大小与文档完全一致；`user_info` 确为「同济大学 / 刘 / 若愚」
- `TRIGGER` 是 MySQL 8.4 保留字（[官方 keyword 列表](https://dev.mysql.com/doc/refman/8.4/en/keywords.html) 带 (R) 标记）→ 字段用 `trigger_type` 成立
- 赛题一硬性要求、创新性初赛 60% / 总决赛 40%、开源要求、3 人+1 教师、赛道互斥、CodeArts 体验版免费 —— 均已逐字复核成立

### B.4 仍无法核实（如实标注，不填推测）

| 项 | 状态 |
|---|---|
| 赛题一初赛材料模板与分项分值表 | 官网为 SPA 抓不到；北工大附件 2 的 xlsx 下载被 403。**需报名后进系统看，或问责任教师任浩琪(05035)** |
| RDS for MySQL 官方价格 | 华为云价格计算器是 SPA，未取到；文中 ¥282.5 来自第三方估算站，已标注「非官方」 |
| DCS for Redis 官方价格 | 未取到，需控制台核价 |
| NanoEdge AI Studio 是否支持 RISC-V 目标 | 多轮检索无官方证据；但 `mcu` 字段已明确是 cortex-m33，**结论（旧库不可迁移）不受影响** |
| `memory_usage.estimated_ram/flash` 的单位 | metadata 未标注；对照 `optimization_info.max_flash: 512000`（字节）推断为 KB，**文中已标为推断** |
| 同济校内是否有比大赛更严的知识产权加码条款 | 未确认，标 [D] 由指导教师处理 |

---

## 附录 C：关键外部链接

| 用途 | URL |
|---|---|
| 报名页（中国区） | https://e.huawei.com/cn/talent/#/ict/innovation-details?compId=85132021 |
| 大赛手册 PDF（27 页） | https://e.huawei.com/marketingcloud/pep/asset/20000001/Material/212464e4d94143deaad4b1ee7f9dc55f/M3T1A669N1207723985743143006/华为ICT大赛2025-2026%20手册-20251216.pdf |
| 赛题一要求转载 | https://www.10100.com/article/152896034 |
| 同济竞赛目录 PDF | https://ghc.tongji.edu.cn/__local/6/44/4F/BC7220220700B3281CCE6799E4B_0205F811_3CFEB.pdf |
| 上海师大报名通知 | https://xxjd.shnu.edu.cn/18/c3/c27065a858307/page.htm |
| 大连理工赛程通知 | https://chuangxin.dlut.edu.cn/info/1020/16867.htm |
| IoTDA ClientId 生成工具 | https://iot-tool.obs-website.cn-north-4.myhuaweicloud.com |

---

*本文档由 DSH 于 2026-11-02 生成。所有事实性陈述均标注来源；标「未确认」「未取到」处为检索未果，使用时需自行核实。*
