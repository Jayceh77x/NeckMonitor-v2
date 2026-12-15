# 云端（A 黄嘉楚）

FastAPI 服务：接 IoTDA 规则引擎回调、写 RDS/Redis、AI 分析、部署上线。

**先读**：`..\文档\华为ICT创新赛_接口契约.md` §2（IoTDA → 后端）、§4（RDS 五表）、§5（Redis 五键）。
**对外只暴露契约 §3 的七个接口，不要多加。**

## 本目录规划

```
云端\
├─ README.md          本文件
├─ app\               FastAPI 应用
│   ├─ main.py        入口
│   ├─ api\           REST 七接口
│   ├─ models\        RDS 表映射
│   ├─ services\      Redis / AI 分析
│   └─ iotda\         规则引擎回调
├─ migrations\        建表 SQL
├─ .env.example       环境变量模板（真 .env 不入库）
└─ requirements.txt
```

## 本地联调（W1–W2，0 成本）

MySQL + Redis 走 Docker，不依赖真设备：契约 §7.2 有 `mock_device.py`。

## 当前状态

W1：搭骨架 + 建表 + mock 打通。

## 本机 AI 分析预览

独立受保护看板的 ECS 配置与回滚见 [部署文档](deploy/private-dashboard.md)。

在仓库根目录运行 `前端\11.5\Open-AI-Preview.cmd`，浏览器访问 [本机预览](http://127.0.0.1:5175/)。默认设备 `sim-001` 使用合成事件，模型响应为本机模拟。后端独立监听 `127.0.0.1:8803`，正式云端看板入口单独运行。

已有授权的本机工程 SQLite 可直接作为只读数据源。ECS 使用 MySQL 时，由具备读取权限的操作者在已授权的管理工具中选定设备和时间范围，将下列查询结果以带表头的 UTF-8 CSV 保存到组内本机目录。把设备和 Unix 秒边界替换为已授权的范围。时间窗采用左闭右开，空会话、姿态和固件字段导出为空字符串。

```sql
SELECT device_id, COALESCE(session_id, '') AS session_id, ts,
       COALESCE(CAST(posture_class AS CHAR), '') AS posture_class,
       bad_duration_s, pitch, roll, motion_var, battery,
       COALESCE(fw_ver, '') AS fw_ver, trigger_type
FROM posture_event
WHERE device_id = 'your-device-id' AND ts >= 1764547200 AND ts < 1764633600
ORDER BY ts;
```

在仓库根目录导入 CSV，再用同一 PowerShell 启动看板。导入会创建新文件。已有源库可跳过导入这一步，直接在 `NECKMON_AI_SOURCE` 中指定其路径。

```powershell
Push-Location .\云端
& .\.venv\Scripts\python.exe -m app.local_ai --import-events ../_tmp/authorized-events.csv --import-only --source ../_tmp/authorized-local.sqlite3 --device your-device-id
Pop-Location
$env:NECKMON_AI_SOURCE = (Resolve-Path .\_tmp\authorized-local.sqlite3).Path
$env:NECKMON_AI_STORE = Join-Path (Resolve-Path .\_tmp).Path 'authorized-ai.sqlite3'
$env:NECKMON_AI_DEVICE = 'your-device-id'
$env:NECKMON_AI_REPORT_DATE = '2025-12-01'
& .\前端\11.5\Open-AI-Preview.cmd
```

报告写入独立 SQLite。事件快照对应导出时刻，后续 ECS 上报需要重新导出。实时调度需要一个持续接收事件的本机 SQLite 来源。窗口分析只累计间隔不超过 120 秒的相邻同会话佩戴点，不良增量取窗口内合格上报。独立后端默认关闭定时任务，使用 `--schedule` 显式启动。按北京时间每 15 秒检查，日报覆盖当日 00:00 至 22:00，七日建议基于至少三个合格完整日，干预对照要求前后各至少三个合格完整日。

真实模型仅通过单独的本机后端启动参数 `--mode deepseek --verified-firmware <已核验版本>` 和进程变量 `LOCAL_AI_DEEPSEEK_KEY` 启用。发送字段为分析类型、汇总秒数、样本数和角度峰值，模型输出映射到预定义建议。定时执行真实模型额外需要显式传入 `--allow-automatic-model`。启动脚本的 SQLite 模式使用本地规则降级，合成预览无法启用真实模型。
