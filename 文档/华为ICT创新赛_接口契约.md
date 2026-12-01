# 华为 ICT 创新赛 · 接口契约（冻结版 v1.4.2）

> 定稿：2026-11-02 ｜ **冻结日：2026-11-09（周一，W1 末）**
>
> **v1.4.1 变更（2026-11-10，A，示例自检）**：**只修示例数值，不改任何字段定义、类型、取值范围与校验规则**。①§1.3 示例 `ts` 由 `1730559600`（2024-11-02T15:00:00Z）改为 `1793629800`，与同示例的 `event_time=20261102T143000Z` 严格对齐；②§1.3 示例 `pitch` 由 `-320` 改为 `3200`——原值符号与 §1.4「低头为正、抬头为负」相反（该示例 `posture_class=2` 是重度低头），且量级与 `云端/simulate_data.py` 的 class 2（3400±200）不符；③§1.3 示例 `bad_duration_s` 由 `95` 改为 `45`——原值超过 §1.4「单条超过 60 时云端按 60 计」的节流上限，示例本身即不可达；④§7.2 `mock_device.py` 中同源的 `bad_duration_s: 95` / `pitch: -320` 一并改为 `45` / `3200`，避免同一文档两处互相矛盾。**B/C 无需改代码**（示例值不参与任何实现）。
>
> **v1.4 变更（2026-11-08，A，真栈自检后修订）**：①**时长口径落地**：`bad_total_s = Σ min(bad_duration_s, 60)`（仅 class 1/2），`total_s = Σ 会话时长`（同一 `session_id` 的 max(ts)−min(ts)，不足 60 s 按 60 计，class 3 事件不计入），`bad_ratio = bad_total_s / total_s`（详见 §3.2）；②`session_id`/`posture_class` 改为**条件必填**——`trigger=3`（每日基线）时可省略，其余 trigger 必填（§1.4）；③`posture_class=3`（非佩戴）**既不计不良时长也不计监测时长**，设备摘下时应上报一条 class 3 作为**会话结束标记**（§1.5）；④§4 表结构 DDL 全面对齐后端实现（`device_id` 主键、`bad_duration_s` 列、`trigger_type`、五表）；⑤§5 `sess:cur` 类型修正为 **Hash**；⑥单条 `bad_duration_s` 超过 60 时云端按 60 计（防重复累加）。
>
> **v1.3 变更（2026-11-06，A）**：`/report/daily`、`/report/trend`、`/advice` 的查询参数由 `user_id` 改为 `device_id`（本项目无登录体系，`device_id` 是唯一可用键）；**响应字段不变**，以后端按本契约补齐为准。
>
> **v1.2 变更（2026-11-05，A 核对华为云官方文档后修订）**：①`event` 取值由 `property_report` 改回官方定义的 **`report`**（依据《设备属性上报通知》api-iothub/iot_06_v5_01202.html 表 1）；②`bad_duration_s` 明确为**增量**而非累计值（依据 §2.2 第 4 步 `INCRBY`）；③`advice` 表补 `feedback_helpful`/`feedback_note`/`feedback_at` 三列，给 `/advice/{id}/feedback` 一个落点；④`hourly` 明确按 **UTC+8** 切小时；⑤§2.2 补注：官方推送可能携带 `event_time_ms`/`request_id`/`header.tags`/`header.gateway_id`，后端必须忽略未知字段。
>
> v1.1 变更（2026-11-02 同日自检）：①Password 由 base64 改 **hex**、且明确 hmac 的 key=时间戳/msg=secret；②`eventTime` 改回 **`event_time`**（华为云两份官方文档打架，以 API 参考为准）；③`battery` 增 255=未测量；④补 64 KB / 1 MB·s⁻¹ / 需标准版三条平台限制；⑤删除无出处的「41.6 µA→461 µA」。详见第 9 节。
>
> 冻结后任何人不得单方面修改。要改 → 在群里发一条变更记录（谁 / 改什么 / 为什么 / 影响谁），三方确认后由 A 更新本文件并升版本号。
>
> 适用：A（云端）、B（硬件固件）、C（前端）。**三方在 W1 结束前只共享本文件，各自对着它开发，W3 才合体。**

---

## 0. 一分钟速览

```
设备 ──MQTT/TLS──> IoTDA ──规则引擎HTTP──> ECS(FastAPI) ──> RDS + Redis
                                                    │
                                                    └──REST──> Web(Vue/React)
```

- 设备只往 IoTDA 报**属性**，不报原始波形。
- 后端从 IoTDA 收数据（规则引擎 HTTP 推送），也提供 `POST /api/v1/events` 作为备用通道与本地 mock。
- 前端只调 REST。

---

## 1. 设备侧 → IoTDA（MQTT）

### 1.1 连接参数

| 项 | 值 |
|---|---|
| Broker 域名 | `<IoTDA实例域名>`（控制台「总览」页可见） |
| 端口 | `1883` 明文（仅调试） / `8883` MQTTS（**正式必须用这个，且设备侧要预置 CA 证书**） |
| ClientID | `{device_id}_0_0_{YYYYMMDDHH}`（4 段：设备ID / 身份标识类型 0 / 密码签名类型 0=不校验时间戳 1=校验 / 时间戳） |
| Username | `{device_id}` |
| Password | `hex( hmac_sha256( key=YYYYMMDDHH, msg=device_secret ) )` —— **64 位小写十六进制字符串** |
| KeepAlive | 120 s |
| 遗嘱 | 不支持 |
| QoS | 0 或 1（**不支持 QoS2、不支持 retain**） |

**时间戳 `YYYYMMDDHH`** 是 UTC 小时，例：2026-11-02 14:30 UTC → `2026110214`。

> ⚠️ **Password 必须 hex，不是 base64。** 官方原文：「生成的哈希值通用一个长度为 64 位的十六进制字符串来表示」；`/v5/device-auth` 接口也规定 password「取值范围固定长度 64」。
>
> ⚠️ **key/msg 顺序：key=时间戳，msg=secret。** 官方同一页有两处矛盾表述（文字写「以时间戳为密钥，对 secret 加密」= 对；公式写 `hmacsha256("secret","时间戳")` = 错）。以官方数值样例为准：secret=`12345678`、ts=`2025041401` → 期望 `c75150e6cb841417396819e4d2ee4358a416344a03a083e3a8567074ddec820a`；实测 `hmac.new(ts, secret)` 得此值，`hmac.new(secret, ts)` 得 `75e7262705ff85203403e600f652133f9cac4e4d1400b44f3582e778a97f6c36`（不符）。
>
> Python 正确写法：
> ```python
> import hmac, hashlib
> password = hmac.new(ts.encode(), secret.encode(), hashlib.sha256).hexdigest()
> ```

**ClientID 生成工具**：https://iot-tool.obs-website.cn-north-4.myhuaweicloud.com

### 1.2 上报 Topic

```
$oc/devices/{device_id}/sys/properties/report
```

### 1.3 Payload

```json
{
  "services": [
    {
      "service_id": "posture",
      "properties": {
        "ts": 1793629800,
        "session_id": "a1b2c3d4e5f6",
        "posture_class": 2,
        "bad_duration_s": 45,
        "pitch": 3200,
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

> ⚠️ **`event_time` 是下划线，且与 `service_id`/`properties` 同级**（在 `services[]` 元素里），不是写进 `properties` 内部。
>
> ⚠️ **华为云两份官方文档字段名不一致**：[API 参考·设备属性上报](https://support.huaweicloud.com/api-iothub/iot_06_v5_3010.html) 用 `event_time`（下划线，另有可选的 `event_time_ms`），[最佳实践·数据上报](https://support.huaweicloud.com/bestpractice-iothub/iot_bp_00016.html) 用 `eventTime`（驼峰）。**本契约统一用 `event_time`**：设备上报走 `properties/report` 接口，API 参考是该接口的正式定义；平台向下游转发时也是 `event_time`（[设备属性上报通知](https://support.huaweicloud.com/api-iothub/iot_06_v5_01202.html) 表 6 字段名 `event_time`）。联调若报解析失败，只改这一处、别两处都改。

### 1.4 字段定义

| 字段 | 类型 | 必填 | 取值范围 | 说明 |
|---|---|---|---|---|
| `ts` | int32 | ✅ | Unix 秒 | 设备侧事件时间 |
| `session_id` | string(12) | ⚠️ | hex | 佩戴会话 ID，每次戴上生成新值、摘下即失效。**`trigger=3`（每日基线）时可省略**，其余 trigger 必填；省略时以 NULL 落库、不参与时长/会话统计，但 `battery` 会被设备状态接口读到 |
| `posture_class` | int8 | ⚠️ | 0/1/2/3 | 0 正常；1 轻度低头；2 重度低头；3 非佩戴（摘下）。**`trigger=3` 时可省略**，其余 trigger 必填。**class 3 既不计不良时长也不计监测时长**，仅作会话结束标记 |
| `bad_duration_s` | int16 | ✅ | 0–65535 | **本次上报的新增不良秒数（增量，非累计值）**。云端用 `INCRBY sess:cur:{device_id}` 叠加成会话总量；设备若改报累计值，云端会重复累加。**单条超过 60 时云端按 60 计**（节流规则决定单条最多覆盖 60 s） |
| `pitch` | int16 | ✅ | −18000–18000 | 俯仰角 ×100（度）。**符号约定：低头（前倾）为正、抬头为负**；若传感器安装方向相反，固件必须在内部取反后再上报，云端不做符号猜测 |
| `roll` | int16 | ✅ | −18000–18000 | 横滚角 ×100（度） |
| `motion_var` | int16 | ✅ | 0–32767 | 5 s 窗口内加速度方差 |
| `battery` | int8 | ✅ | 0–100 或 255 | 电量百分比；**255 = 未测量**（XIAO ESP32-C3 无法软件读电量，须外接 200 kΩ 分压到 A0，见执行方案 §2.3） |
| `fw_ver` | string(16) | ✅ | semver | 固件版本 |
| `trigger` | int8 | ✅ | 1/2/3/4 | 1 阈值触发；2 用户同步；3 每日基线；4 断网补传 |
| `ts_valid` | int8 | ✅ | 0/1 | 1 已 SNTP 校时；0 未校时。**云端当前不落库**（`posture_event` 无此列），仅用于固件决定 `event_time` 是否可信；保留字段以免将来改协议 |
| `event_time` | string | ⚠️ | `yyyyMMddTHHmmssZ` | **`ts_valid=1` 时必须带；`ts_valid=0` 时禁止带**（由平台打时间戳） |

**约束**

- **不上传原始波形**、不上传 6 轴原始序列。只传上面这些统计量。
- `service_id` 固定 `posture`，物模型里必须同名。
- 单条 payload 设计上限 **1 KB**（这是**我们自己的**设计约束，不是平台限制；[平台限制](https://support.huaweicloud.com/usermanual-iothub/iot_01_0326.html)是单条消息 ≤ **64 KB**）。

### 1.5 上报节流（设备侧必做）

| 场景 | 行为 |
|---|---|
| 无事件 | 不上报。设备深睡，每 60 s 醒来采一次判定 |
| `posture_class` 未变化且 `bad_duration_s` 增量 < 60 | 不上报 |
| 同一 `posture_class` 持续 | 最多每 60 s 报一次 |
| 摘下设备 | **上报一条 `posture_class=3`（`bad_duration_s=0`）作为会话结束标记**，云端用它切分 `session_id` 的会话时长 |
| 每日基线 | 每天本地时间 03:00 报一次（`trigger=3`），仅 `battery` + `fw_ver` + `ts`，**不带 `session_id`/`posture_class`** |
| 断网补传 | 重连后按时间顺序补传，间隔 ≥ 1 s，最多 200 条 |

---

## 2. IoTDA → 后端（规则引擎 HTTP 推送）

### 2.1 规则配置

- 触发源：`设备属性上报`
- 动作：`数据转发 → HTTP/HTTPS 推送`
- 推送 URL：`http://<EIP>:8080/api/v1/iotda/push`

> ⚠️ 规则引擎要求：推送 URL 用**域名**时长度不得超过 64 位；HTTP 不需 CA 证书，HTTPS 需上传 CA。我们用 IP，不受长度限制。
>
> ⚠️ [官方限制](https://support.huaweicloud.com/usermanual-iothub/iot_01_0024.html)：**通过公网进行数据转发流量不超过 1 MB/s，超过后消息会直接丢弃（不报错）**。我们单条 <1 KB、每分钟最多 1 条，远低于阈值。另：转发到 RDS for MySQL、使用 SQL 语句编辑，**均要求标准版实例**（基础版不支持）——我们开通的就是标准版免费单元 S0，满足。

### 2.2 后端收到的格式（IoTDA 标准转发格式）

```json
{
  "resource": "device.property",
  "event": "report",
  "event_time": "20261102T143000Z",
  "notify_data": {
    "header": {
      "device_id": "65a1b2c3d4e5f6a7b8c9d0e1_esp32c3",
      "product_id": "65a1b2c3d4e5f6a7b8c9d0e1",
      "app_id": "...",
      "node_id": "esp32c3"
    },
    "body": {
      "services": [
        {
          "service_id": "posture",
          "properties": { "...同 1.4..." },
          "event_time": "20261102T143000Z"
        }
      ]
    }
  }
}
```

> ⚠️ **`event` 取值是 `report`，不是 `property_report`**（官方《设备属性上报通知》表 1）。后端解析时**不要把 `event` 当硬性校验条件**，否则真实推送会被全部拒绝。
>
> ⚠️ 官方报文还可能携带本节未列出的字段：顶层 `event_time_ms`、`request_id`，以及 `notify_data.header.tags`、`header.gateway_id`、`app_id`。**后端解析必须忽略未知字段**，不得使用 `extra="forbid"` 一类严格模型。

**后端接收顺序（以本顺序为准）**

```
1. Redis SETNX dedup:evt:{device_id}:{ts} → 已存在则直接返回 200（不重复写库）
2. 写库（同一事务）：device 不存在则自动建，再写 posture_event
   失败 → RPUSH queue:events 并返回 200（平台不重试，服务启动时自动重放）
3. Redis 状态更新：SET dev:online、维护 sess:cur（trigger=3 不更新）、删日报缓存
   失败 → 只记日志、不影响第 2 步的写入结果
4. 返回 200 {"result_code":0}
```

> **为什么是这个顺序**：第 2 步是唯一不可恢复的动作（数据丢了就真丢了），所以放在最前；Redis 侧的在线态/会话态/缓存全是可重建的派生数据，失败可以安全降级为 no-op。早期文档写成"先 Redis 后写库"，与实现不符，v1.4 一并按实现校正。

> IoTDA 要求响应体 `{"result_code":0}`，否则视为推送失败会重试。任何解析异常也必须兜住返回 200（见 §2.1 注意事项）。

---

## 3. 后端 → 前端（REST）

Base：`http://<EIP>:8080/api/v1`
统一响应包：

```json
{ "code": 0, "msg": "ok", "data": { } }
```

`code`：**当前实现的全部业务码**（新增须在此登记）：

| code | 含义 | 出现位置 |
|---|---|---|
| 0 | 成功 | 所有接口 |
| 1001 | 参数校验失败 | 请求体/查询参数不合法（HTTP 422） |
| 4004 | 建议不存在或已删除 | `POST /advice/{id}/feedback` |
| 5000 | 服务器内部错误（兜底） | 未捕获异常（HTTP 500） |
| 5001 | 日报生成失败 | `GET /report/daily` |
| 5002 | 趋势生成失败 | `GET /report/trend` |
| 5003 | 事件落库失败（已入兜底队列） | `POST /events` |
| 5004 | 建议生成失败 | `GET /advice` |
| 5005 | 反馈写入失败 | `POST /advice/{id}/feedback` |

> 业务错误统一走 HTTP 200 + `code≠0`；只有参数校验（422）与未捕获异常（500）保留非 200 状态码。

### 3.1 接口清单

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/events` | 备用 HTTP 通道 + 本地联调 mock |
| GET | `/report/daily?device_id={id}&date={YYYY-MM-DD}` | 单日报表 |
| GET | `/report/trend?device_id={id}&days=14` | 趋势 |
| GET | `/advice?device_id={id}` | 当前建议 |
| POST | `/advice/{id}/feedback` | 干预反馈 |
| GET | `/device/{device_id}/status` | 在线状态 / 电量 |
| GET | `/group/overview` | 群体视图：同日各设备不良占比降序排行（响应结构见 §3.7） |

### 3.2 `GET /report/daily`

响应 `data`：

```json
{
  "date": "2026-11-25",
  "bad_total_s": 4320,
  "session_cnt": 3,
  "worst_hour": 14,
  "risk_level": 2,
  "hourly": [
    { "hour": 0, "bad_s": 0 },
    { "hour": 14, "bad_s": 1800 }
  ]
}
```

`risk_level`：0 良好 / 1 关注 / 2 预警 / 3 高风险。

> **时长口径（v1.4 冻结）**：设备上报是**稀疏事件流**（无事件不上报，见 §1.5），不能按报文条数推时长。定义如下：
>
> - `bad_total_s`（即 `bad_s`）= 当日所有事件的 `min(bad_duration_s, 60)` 之和，**只统计 `posture_class` 为 1/2 的事件**；class 3 与 trigger=3 不计。
> - `total_s`（监测时长）= 当日各**会话**时长之和：同一 `session_id` 按 `max(ts) − min(ts)` 计（不足 60 s 按 60 计）；class 3 事件参与会话起止计算（它是结束标记）但自身不新增时长。**仅含 class 3 事件的会话（从未有效佩戴）不计入 `total_s` 与 `session_cnt`**。
> - `bad_ratio` = `bad_total_s / total_s`（`total_s=0` 时为 0）。
>
> **阈值**：`risk_level` 分界为 `bad_ratio` ≥ 0.15 / 0.30 / 0.50（1/2/3 级），以本节为准，后端 `stats.risk_level_of` 与建议文案共用此常量。

> **时区**：`date` 与 `hourly[].hour` 一律按**东八区（UTC+8）**自然日/自然小时切分。设备上报的 `ts` 是 Unix 秒（UTC），后端统计时必须先转 UTC+8 再分桶，**不得直接用 UTC 切日**，否则晚上 8 点后的数据会落到第二天。

### 3.3 `GET /report/trend`

响应 `data`：

```json
{
  "days": 14,
  "series": [
    { "date": "2026-11-12", "bad_total_s": 5400, "risk_level": 2 },
    { "date": "2026-11-13", "bad_total_s": 4800, "risk_level": 2 }
  ],
  "baseline": { "bad_total_s_mean": 5100, "bad_total_s_std": 900 },
  "trend": "improving"
}
```

`trend`：`improving` / `stable` / `worsening`。

### 3.4 `GET /advice`

响应 `data`：

```json
{
  "advice_id": 12,
  "issued_at": "2026-11-25T10:00:00+08:00",
  "advice_type": "posture_reminder",
  "content": "你下午 14–15 点低头最集中，建议这个时段每小时起身 2 分钟。",
  "evidence": {
    "worst_hour": 14,
    "baseline_deviation_pct": 38.2
  },
  "eval_window_days": 7,
  "effect_pct": null
}
```

`effect_pct` 在评估窗口结束后由后台任务回填（改善为正、恶化为负）。

### 3.5 `POST /advice/{id}/feedback`

请求体：

```json
{ "helpful": true, "note": "提醒太频繁" }
```

落库位置：`advice` 表 `feedback_helpful`（1=有帮助 / 0=没帮助）、`feedback_note`、`feedback_at`。
`note` 可选，最长 255 字符；`helpful` 必填。

### 3.6 `GET /device/{device_id}/status`

```json
{
  "device_id": "65a1b2c3d4e5f6a7b8c9d0e1_esp32c3",
  "online": true,
  "battery": 87,
  "fw_ver": "0.1.0",
  "last_seen": "2026-11-25T14:31:02+08:00"
}
```

`online` 判定：`dev:online:{device_id}` 存在即为 true。
`battery=255` 表示**未测量**（设备未接分压电路或本次未采到），前端必须渲染为"未测量 / --"，**不得显示 255%**。

### 3.7 `GET /group/overview`

查询参数：`date`（可选，`YYYY-MM-DD`，缺省为 UTC+8 今天）。

```json
{
  "date": "2026-11-25",
  "items": [
    {
      "rank": 1,
      "device_id": "sim-001",
      "online": true,
      "total_s": 28800,
      "bad_s": 3600,
      "bad_ratio": 0.125,
      "avg_pitch": 1998.5
    }
  ]
}
```

- `items` 按 `bad_ratio` 降序（同值再按 `bad_s` 降序），`rank` 从 1 开始。
- 只包含当日有事件的设备；各字段口径与 §3.2 一致。
- 无数据时 `items` 为 `[]`（不是 `null`）。

---

## 4. 数据库（RDS for MySQL 8.0）

> **v1.4：以下 DDL 与后端 ORM（`云端/app/models.py`）逐列对齐，W4 在 RDS 建表照抄本节即可。** 与 v1.2 的差异：全部表主键统一 `device_id`（无登录体系）；`posture_event` 落 `bad_duration_s`；`session_id`/`posture_class` 可空（trigger=3 基线报文）；`daily_stat`/`advice` 字段对齐实现。

```sql
CREATE TABLE app_user (
  id         BIGINT PRIMARY KEY AUTO_INCREMENT,
  open_id    VARCHAR(64) NOT NULL,
  nickname   VARCHAR(64) NOT NULL DEFAULT '',
  created_at DATETIME,
  UNIQUE KEY ix_app_user_open_id (open_id)
);

CREATE TABLE device (
  device_id    VARCHAR(64) PRIMARY KEY,
  user_id      BIGINT,
  product_id   VARCHAR(64),
  fw_ver       VARCHAR(32),
  last_seen_at DATETIME,
  created_at   DATETIME,
  KEY ix_device_user (user_id)
);

CREATE TABLE posture_event (
  id             BIGINT PRIMARY KEY AUTO_INCREMENT,
  device_id      VARCHAR(64) NOT NULL,
  session_id     VARCHAR(12) NULL,
  ts             INT NOT NULL,
  posture_class  SMALLINT NULL,
  bad_duration_s INT NOT NULL DEFAULT 0,
  pitch          INT NOT NULL DEFAULT 0,
  roll           INT NOT NULL DEFAULT 0,
  motion_var     INT NOT NULL DEFAULT 0,
  battery        SMALLINT NOT NULL DEFAULT 255,
  fw_ver         VARCHAR(32) NULL,
  trigger_type   SMALLINT NOT NULL,
  created_at     DATETIME,
  KEY ix_posture_event_device_ts (device_id, ts)
);

CREATE TABLE daily_stat (
  id         BIGINT PRIMARY KEY AUTO_INCREMENT,
  device_id  VARCHAR(64) NOT NULL,
  stat_date  DATE NOT NULL,
  total_s    INT NOT NULL DEFAULT 0,
  bad_s      INT NOT NULL DEFAULT 0,
  bad_ratio  FLOAT NOT NULL DEFAULT 0,
  avg_pitch  FLOAT NOT NULL DEFAULT 0,
  avg_roll   FLOAT NOT NULL DEFAULT 0,
  updated_at DATETIME,
  UNIQUE KEY uq_daily_stat_device_date (device_id, stat_date)
);

CREATE TABLE advice (
  id               BIGINT PRIMARY KEY AUTO_INCREMENT,
  device_id        VARCHAR(64) NOT NULL,
  advice_text      VARCHAR(512) NOT NULL,
  level            INT NOT NULL DEFAULT 0,
  effect_pct       INT NULL,
  created_at       DATETIME,
  feedback_helpful SMALLINT NULL,
  feedback_note    VARCHAR(255) NULL,
  feedback_at      DATETIME NULL,
  KEY ix_advice_device (device_id)
);
```

> **`trigger` 是 MySQL 保留字**，表字段名为 `trigger_type`（旧文档 `trigger` 列名作废）。MQTT payload 里仍叫 `trigger`，后端做映射。B 和 C 都不用管这个差异。
>
> `advice.effect_pct`：**创建时为 NULL**，评估窗口（7 天）结束后由后端按「签发前一周日均不良时长 → 后一周日均不良时长」的改善百分比回填（改善为正、恶化为负）。

---

## 5. Redis（DCS）

| Key | 类型 | TTL | 作用 |
|---|---|---|---|
| `dev:online:{device_id}` | String | 300 s | 在线状态 |
| `sess:cur:{device_id}` | **Hash**（fields: `session_id` / `bad_duration_s` / `started_at`） | 6 h | 当前会话累计不良秒数（`HINCRBY bad_duration_s`，即 §1.4 的增量叠加） |
| `dedup:evt:{device_id}:{ts}` | String | 600 s | `SETNX` 去重 |
| `queue:events` | List | — | 写库失败缓冲（**服务启动时自动重放**，重放按 `device_id+ts` 防重） |
| `cache:report:daily:{device_id}:{date}` | String | 300 s | 报表缓存 |

**`sess:cur` 的维护规则（v1.4 明确）**

- **换会话时整个 Hash 重建**：收到与当前 `session_id` 不同的会话报文，一次性覆盖 `session_id` / `bad_duration_s=0` / `started_at`——B 每个 session 都从零开始累计，靠的就是这条；只改字段不清零会让新会话继承上一段的累计值。
- 同一会话内只 `HINCRBY bad_duration_s`（增量叠加）并刷新 TTL。
- `trigger=3` 基线报文**不更新** `sess:cur`（没有 `session_id`，更新会把当前会话误清零）。
- **Redis 不可用时全部降级为 no-op**：不阻止写库、不影响接口返回；此时去重与在线态失效，属预期行为。

**`queue:events` 的重放规则（v1.4 明确）**

- 服务启动时逐条 `LPOP` 重放，**重放前先删对应 `dedup:evt:{device_id}:{ts}`**（当初写库失败时该 key 已写入，不清会被自己挡住、数据永久丢失）。
- **无法通过 schema 校验的条目：记录 error 日志后丢弃**——这类数据即使重放也入不了库，留着会变成毒丸、阻塞后续条目。
- 重放时数据库仍不可用的条目：重新入队并中止本次重放，下次启动再试。

---

## 6. 三方各自的边界

### 6.1 B（固件）只做

- 20 Hz 采样 → 5 s 滑窗 → 算 `pitch/roll/motion_var/bad_duration_s/posture_class`
- 按 1.5 节节流规则决定报不报
- 按 1.1/1.2/1.3 连 IoTDA 并上报
- 断网补传、SNTP 校时、深睡管理

**不做**：不管后端、不管数据库、不管 Web。IoTDA 控制台看到数据就算 B 完成 W2 的活。

### 6.2 A（云端）只做

- `POST /api/v1/iotda/push` 收 IoTDA 推送
- 第 2.2 节的 6 步处理
- 第 3 节全部 REST
- 云端 AI 分析（个性化基线 + 干预归因）
- 华为云部署

**不做**：不碰固件，不碰前端组件。

### 6.3 C（前端）只做

- 对着第 3 节写页面
- **在 A 的接口没好之前，用 mock**：把 3.2–3.6 的响应样例存成 JSON，直接 `fetch` 本地文件
- 图表、移动端适配、演示视频、PPT 视觉

**不做**：不改接口字段，不猜字段名。缺字段就在群里要，由 A 改契约。

---

## 7. 本地联调方案（W1–W2 用）

### 7.1 A 的本地环境

```bash
# MySQL + Redis 用 Docker，0 成本
docker run -d --name mysql8 -p 3306:3306 \
  -e MYSQL_ROOT_PASSWORD=dev123 -e MYSQL_DATABASE=ict \
  mysql:8.0

docker run -d --name redis7 -p 6379:6379 redis:7-alpine
```

连接串走环境变量：

```
DATABASE_URL=mysql+pymysql://root:dev123@127.0.0.1:3306/ict
REDIS_URL=redis://127.0.0.1:6379/0
```

### 7.2 模拟设备（A 用，不依赖 B）

```python
# mock_device.py —— 用 paho-mqtt 冒充真设备打 IoTDA
import hmac, hashlib, time, json, paho.mqtt.client as mqtt

DEVICE_ID     = "<你的device_id>"
DEVICE_SECRET = "<你的device_secret>"
SERVER        = "<实例域名>"

ts    = time.strftime("%Y%m%d%H", time.gmtime())          # UTC 小时，YYYYMMDDHH
# ⚠️ key=时间戳, msg=secret；结果是 64 位小写 hex，不是 base64
pwd   = hmac.new(ts.encode(), DEVICE_SECRET.encode(), hashlib.sha256).hexdigest()
cid   = f"{DEVICE_ID}_0_0_{ts}"

cli = mqtt.Client(client_id=cid, protocol=mqtt.MQTTv311)
cli.username_pw_set(DEVICE_ID, pwd)
cli.connect(SERVER, 1883, 120)
cli.loop_start()

payload = {"services": [{"service_id": "posture", "properties": {
    "ts": int(time.time()), "session_id": "a1b2c3d4e5f6", "posture_class": 2,
    "bad_duration_s": 45, "pitch": 3200, "roll": 45, "motion_var": 180,
    "battery": 87, "fw_ver": "0.1.0", "trigger": 1, "ts_valid": 1},
    "event_time": time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())}]}

cli.publish(f"$oc/devices/{DEVICE_ID}/sys/properties/report", json.dumps(payload), qos=1)
time.sleep(1); cli.loop_stop()
```

> ⚠️ **这段代码有三处必须照抄，不要"顺手改回常规写法"：**
> 1. `hmac.new(ts.encode(), DEVICE_SECRET.encode(), ...)` —— **key 是时间戳、msg 是 secret**，顺序反了连不上。
> 2. `.hexdigest()` —— **不是 base64**。官方：「生成的哈希值通用一个长度为 64 位的十六进制字符串来表示」。
> 3. ClientID 的第三段是 `0`（不校验时间戳）。写 `1` 则平台会校验时间戳，时钟偏差会直接拒连。

### 7.3 联调顺序（不要跳）

```
W1: A 用 mock_device.py 打通 IoTDA（控制台能看到消息）
    → 说明 IoTDA 侧配置正确，与 B 无关
W2: B 用真板子打通 IoTDA（同上）
    → 说明固件侧正确
W2 末: A 配规则引擎 → ECS 收到推送 → 落库
    → 端到端数据链路完成
W3: C 接真 API
```

---

## 8. 变更记录

| 日期 | 版本 | 变更 | 提出人 | 影响方 |
|---|---|---|---|---|
| 2026-11-02 | v1.0 | 初版冻结稿 | A | A/B/C |
| 2026-11-05 | v1.2 | ①`event` 改回 `report`；②`bad_duration_s` 明确为增量；③`advice` 补 feedback 三列；④`hourly` 明确 UTC+8；⑤补注忽略未知字段 | A（核对官方文档） | A/B/C |
| 2026-11-06 | v1.3 | 查询参数 user_id→device_id（无登录体系）；明确响应字段以后端补齐为准 | A | A/B/C |
| 2026-11-08 | v1.4 | ①时长口径冻结（§3.2：`bad_total_s=Σmin(bad_duration_s,60)`、`total_s=Σ会话时长`，class 3 不计）；②`session_id`/`posture_class` 条件必填（trigger=3 可省略）；③摘下报 class 3 作会话结束标记（§1.5）；④§4 DDL 对齐后端实现（五表、`device_id`、`trigger_type`）；⑤§5 `sess:cur` 修正为 Hash、`queue:events` 启动重放；⑥risk_level 阈值 0.15/0.30/0.50 写入契约；⑦**另含文档补齐**（§2.2 接收顺序、§3.7 群体视图、§1.4 字段语义、§5 键名与会话重置、§3 错误码表），**无行为变更，B/C 无需为此改代码** | A（真栈自检发现时长口径结构性缺陷） | A/B/C |
| 2026-11-10 | v1.4.1 | **只修示例数值，字段定义零改动**：§1.3 示例 `ts` 1730559600→1793629800（与 `event_time` 对齐）、`pitch` −320→3200（符号与量级按 §1.4 低头为正）、`bad_duration_s` 95→45（不超 60 节流上限）；§7.2 `mock_device.py` 同源数值同步改。无行为变更，B/C 无需改代码 | A（示例自检） | A/B/C |
| 2026-12-01 | v1.4.2 | **文档错误修正 + 口径明确化，字段定义零改动**：①§7.1 环境变量 `DB_URL`→`DATABASE_URL`（与代码 `config.py` 一致）；②§7.2 示例 `session_id` 改 12 位 hex `a1b2c3d4e5f6`（原 `mock00000001` 不符合 §1.4 格式）；③§3.2 补「仅含 class 3 事件的会话不计入 `total_s` 与 `session_cnt`」（对齐后端修复，消除 bench 报文虚增时长）；④删除首行编辑残留文本。B/C 无需改代码 | A（全项目审查后修复） | A/B/C |

---

## 9. 常见坑（都是会真实踩到的）

| 坑 | 表现 | 解法 |
|---|---|---|
| ClientID 里的时间戳用了本地时间 | 连接被拒 `bad username or password` | 必须用 **UTC** 小时 |
| Password 用了 base64 | 连接被拒 | **是 hex**：`hmac.new(ts, secret, sha256).hexdigest()`，64 位小写十六进制 |
| Password 的 hmac key/msg 写反 | 连接被拒 | **key=时间戳，msg=secret**。官方文字公式与数值样例自相矛盾，以样例为准 |
| payload 里 `event_time` 格式写错 | 平台按接收时间落库，数据时间全错 | `yyyyMMddTHHmmssZ`，UTC |
| `ts_valid=0` 还带了 `event_time` | 平台用错时间 | 未校时就别带 |
| 把 `event_time` 写进 `properties` 里 | 平台忽略，当普通属性 | 与 `service_id`/`properties` **同级** |
| QoS2 | 连接直接断 | 只能 0 或 1 |
| retain | 消息不投递 | IoTDA 不支持 retain |
| 规则引擎推送 URL 用域名且超 64 位 | 保存规则报错 | 用 IP |
| 规则引擎公网转发超 1 MB/s | 消息被直接丢弃，无报错 | 我们单条 <1 KB、每分钟最多 1 条，不可能触顶 |
| 后端返回体不是 `{"result_code":0}` | IoTDA 一直重试 | 固定返回这个 |
| ESP32-C3 深睡电流降不下来 | 实测远高于官方 44 µA | RTC GPIO 只有 GPIO0–5，数字 GPIO 是 6–21；`gpio_deep_sleep_hold_en()` 只作用于 RTC GPIO。逐个排查 GPIO0–5 与 I2C 上拉的静态漏电，别乱开 hold |
| 小程序方案 | 卡在备案 + HTTPS + 白名单 | 不用小程序，用 EIP:8080 的 H5 |

---

*本契约由 DSH 于 2026-11-02 生成，与 `华为ICT创新赛_执行方案.md` 配套使用。*
