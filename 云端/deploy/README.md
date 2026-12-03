# NeckMonitor 云端部署（ECS · Ubuntu 22.04 · 无 Docker）

目标机：`115.175.44.10`（内网 `192.168.0.85`），华东-上海一，2C4G/40G。
后端以 systemd 服务 `neckmon-api` 运行，监听 `0.0.0.0:8080`，数据落本机 MySQL `neckmon` 库 + Redis（后续切 RDS/DCS 只需改 `.env`）。

## 文件清单

```
云端/deploy/
├── bootstrap.sh          # 幂等主安装脚本（12 步，失败即停）
├── init_mysql.sql        # 契约 v1.4.2 §4 五表 + 唯一约束，可重复执行
├── .env.example          # 环境变量模板（仅占位符）
├── neckmon-api.service   # systemd 单元（与 bootstrap.sh 安装的一致）
├── versions.txt          # 部署自检输出（bootstrap 运行后生成，材料溯源用）
└── README.md
```

## 三步上手

### 1. 把仓库放到 ECS 并准备 DB 密码

在本机（Windows）执行，或任何能 SSH 的机器：

```bash
# 方式一：scp 整个仓库（推荐，私有仓库免 token）
scp -r NeckMonitor-v2 root@115.175.44.10:/root/
# 方式二：ECS 上 git clone（私有仓库需 PAT，略）
```

DB 专用账号密码要求：**仅字母数字、≥12 位**（避免 SQL/URL 转义问题）。不要复用 root 密码。

### 2. 跑 bootstrap.sh

```bash
ssh root@115.175.44.10
cd /root/NeckMonitor-v2
# Windows 传上来的脚本可能带 CRLF 行尾，必须先转 LF，否则 bash 会报 `$'\r': command not found`
sed -i 's/\r$//' 云端/deploy/bootstrap.sh
export NECKMON_DB_PASSWORD='<你的字母数字密码>'
bash 云端/deploy/bootstrap.sh
```

脚本会：改时区 → 切华为云内网 apt 源（省出云流量费）→ 装 MySQL/Redis/Python → 建 2G swap → MySQL 仅监听 127.0.0.1 并建库建号 → Redis 仅本机 + 128mb allkeys-lru → 代码部署到 `/opt/neckmon` 并建 venv 装依赖（PyPI 走华为云镜像）→ 执行建表 SQL → 生成 `/opt/neckmon/.env`（chmod 600）→ 安装并启动 systemd 服务 → 配 logrotate（按天、留 7 天）→ 自检写 `versions.txt`。

**可重复执行**：代码更新后重跑同一命令即可（会覆盖 `/opt/neckmon/app`、重装依赖、重启服务，不丢数据、不重复建 swap/账号）。

### 3. 验收（全部通过才算完成）

```bash
systemctl is-active neckmon-api
# 期望：active

curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/docs
# 期望：200

mysql -e "select count(*) from neckmon.posture_event"
# 期望：能查出数字（初始 0）

redis-cli ping
# 期望：PONG
```

公网验收：浏览器打开 `http://115.175.44.10:8080/docs`，能看到 Swagger 页面。

## .env 怎么填

- **推荐**：不用手填。`bootstrap.sh` 在 `/opt/neckmon/.env` 不存在时，用 `NECKMON_DB_PASSWORD` 自动生成完整文件并 `chmod 600`。
- **手工**：`cp 云端/deploy/.env.example /opt/neckmon/.env`，把 `<NECKMON_DB_PASSWORD>` 换成真实密码，`chmod 600`，然后 `systemctl restart neckmon-api`。
- 改任何配置后都要 `systemctl restart neckmon-api` 生效。

## 查看日志 / 排查

```bash
systemctl status neckmon-api
tail -n 50 /var/log/neckmon/api.error.log
tail -n 50 /var/log/neckmon/api.log
```

## 回滚办法

```bash
# 只回滚服务（保留数据）
systemctl disable --now neckmon-api
rm -f /etc/systemd/system/neckmon-api.service
systemctl daemon-reload

# 如需连数据一起清（不可逆，确认后再执行）
mysql -e "DROP DATABASE neckmon; DROP USER 'neckmon'@'localhost';"

# swap 如需移除
swapoff /swapfile && rm -f /swapfile
# 并删除 /etc/fstab 里 /swapfile 那一行
```

## 后续切 RDS / DCS（W4）

只改 `/opt/neckmon/.env` 两项，然后 `systemctl restart neckmon-api`：

```
DATABASE_URL=mysql+pymysql://<rds用户>:<rds密码>@<rds内网地址>:3306/neckmon?charset=utf8mb4
REDIS_URL=redis://:<dcs密码>@<dcs内网地址>:6379/0
```

RDS 建表直接执行同一份 `init_mysql.sql`（注意把库名/账号换成 RDS 的）。Redis 降级逻辑保留：DCS 抖动时服务仍可运行。

## 人工必须提供的东西

| 项                                          | 用途                       | 是否入库                                    |
| ------------------------------------------- | -------------------------- | ------------------------------------------- |
| ECS root 密码                               | SSH 登录执行部署           | 否，绝不写入任何文件/提交                   |
| `NECKMON_DB_PASSWORD`（字母数字 ≥12 位） | MySQL 专用账号 neckmon     | 否，只进 `/opt/neckmon/.env`（chmod 600） |
| 本地 smoke/contract 两档测试是否已跑过      | 确认部署的代码版本经过验证 | 结果记录进 HANDOFF                          |

> 本目录所有文件不含任何真实密码、设备 secret、AK/SK。
