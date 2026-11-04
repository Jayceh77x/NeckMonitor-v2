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
