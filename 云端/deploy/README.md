# NeckMonitor 云端部署（ECS · Ubuntu 22.04 · 无 Docker）

目标机由部署环境指定。先为当前会话设置 `NECKMON_ECS_SSH_TARGET`（格式为 `user@host`）。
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
scp -r NeckMonitor-v2 "$NECKMON_ECS_SSH_TARGET":/root/
# 方式二：ECS 上 git clone（私有仓库需 PAT，略）
```

DB 专用账号密码要求：**仅字母数字、≥12 位**（避免 SQL/URL 转义问题）。不要复用 root 密码。

### 2. 跑 bootstrap.sh

```bash
ssh "$NECKMON_ECS_SSH_TARGET"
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

公网验收：浏览器打开 `http://ECS_HOST:8080/docs`，能看到 Swagger 页面。

## 建议增强的部署与初赛验收

正式个人页已经通过 `GET /api/v1/advice` 显示建议。A 侧改动位于 `app/config.py`、`app/services/advice.py`、`app/services/deepseek_advice.py`，仍使用原 REST 字段和数据库表。正式站点继续由 C 配置 API 地址和目标设备标识。

### A 和 CodeArts 的交接

1. 在码道中打开以上三处代码，复核建议增强与数据边界。用隔离 SQLite 跑 `python -m unittest test_deepseek_advice -v`，再跑 `smoke_test.py` 和 `contract_test.py`，三项均不加 `--real`。保留码道实际操作、结果和对应提交的录屏。已有三份历史操作录屏在 `云端/开发留证/`，RDS/DCS 与新功能验收需按实际情况另留证。
2. 获发布授权后，先备份目标机上的本次三个 Python 文件，再按同路径更新应用文件。保留现有 `/opt/neckmon/.env` 和库连接配置。使用现有服务重启流程验收。新模块不需要安装额外依赖。
3. 若仅验收规则，保留 `POSTURE_AI_MODE=off`。现网写入和建议路由当前缺少设备级鉴权。联调时先把访问限制在组内授权网络或受鉴权入口后，再由服务端安全注入 `DEEPSEEK_API_KEY`，设 `POSTURE_AI_MODE=deepseek`、`DEEPSEEK_ADVICE_DEVICE_IDS=<逗号分隔的已授权设备ID>`，可选 `DEEPSEEK_MODEL=deepseek-flash`。启用清单只决定目标设备范围，无法证明请求者身份或上报来源。服务对当日新生成且有监测数据的建议请求模型，成功落库后复用当日建议。当前 systemd 使用单进程，若改为多进程，需同步设计共享请求去重。
4. 用已明确标识的测试数据确认事件、日报、建议、个人页一致。成功时建议正文应含「DeepSeek 建议」，不可用时含规则来源提示。仅发送监测秒数与累计不良秒数。上传原始波形、归档回放和持续低头计时仍有各自的数据口径，仅凭已有日报不能计算连续低头时长。

回滚先把 `POSTURE_AI_MODE` 改回 `off` 并在授权窗口重启服务。需要回退代码时，用备份替换 `app/config.py`、`app/services/advice.py`，清理此次新增的适配文件后按原服务流程重启。确认 `systemctl is-active neckmon-api`、`/docs` 和已有设备状态仍正常。数据库没有迁移，已生成的建议保留其当时来源。

### 初赛交付时逐项核实

| 证据 | 当前核查入口 |
| --- | --- |
| 采集到分析 | 真人归档及串口 800 帧的独立回放见 `云端/姿态离线评估/README.md`。实时赛事链路需由 B 带设备录制，记录同一事件的设备版本、IoTDA、后端落库和网页时间，确认不使用 bench 固定姿态值。 |
| 规则和模型 | 本机隔离环境已能用一条合成事件验收现有 REST 和真实 DeepSeek。对外录屏标注合成统计，任何实时真机或独立准确率按实测记录。 |
| 华为云用量 | 核对 ECS、IoTDA，以及 RDS/DCS 等服务的创建或关联。用控制台页面和实际连接结果留证。已有部署的本机 MySQL/Redis 与华为云托管服务分别描述。 |
| 码道与 Skills | 已核对三份历史开发录屏及 `.codeartsdoer/skills/iotda-mqtt-esp32/`、`posture-feature-spec/`。只归档实际使用码道的操作和对应改动。 |
| 材料与访问 | 核对初赛作品收集表顶部要求；逐个打开提交的视频、网页链接和附件，记录测试日与版本。源数据、密钥、装置凭据、个人标识留在组内。 |

## 只读设备上报答辩页

独立入口为 `/review/session`，隐藏于 OpenAPI，直接选择经授权的设备，按北京时间查询最多 30 分钟和 240 条记录。展示设备上报时刻、入库时刻、分类、俯仰/横滚上报点、运动方差和本次不良增量。基线报文的缺省字段保留为空。合格的正常或低头上报汇总为选中记录的不良增量和。点与点之间无插值，没有连续低头或摘下时间推断。报告与图表均不写生产数据，也不触发模型。

本机启动前在服务环境设置 `SESSION_REVIEW_ENABLED=true`、`SESSION_REVIEW_DEVICE_IDS=<逗号分隔的授权设备>` 和唯一随机 `SESSION_REVIEW_PASSWORD`。凭据通过服务端私有环境注入。浏览器访问 [本机入口](http://127.0.0.1:8080/review/session)，用户名 `review`。

当前 ECS 为 HTTP 公网接口，答辩页在公开 HTTP 返回 404。使用已授权的 SSH 身份创建本机隧道，保持终端运行，并打开 [隧道入口](http://127.0.0.1:8802/review/session)。登录用部署时注入的私人凭据。

```powershell
ssh -N -L 127.0.0.1:8802:127.0.0.1:8080 "$NECKMON_ECS_SSH_TARGET"
```

由有权限的 A 在个人 SSH 终端只读取 `/opt/neckmon/.env` 中 `SESSION_REVIEW_PASSWORD` 这一项，私下提供给获准访问的人。录屏中保留结果页面，避开登录输入。公开明文 HTTP 在 Basic 解析之前返回 404，不发认证挑战。环回同时要求连接方和请求主机为回环；HTTPS 依据服务收到的 ASGI scheme。现网核对了 Uvicorn 未配置额外的代理信任范围。若以后加入 HTTPS 代理，复核可信代理只能覆盖实际代理地址，客户端不能自行提供有效转发头。

页面默认关闭，同时要求名单、凭据和 HTTPS 或本机回环。首次开启只选本次已获展示授权的设备。可改回 `SESSION_REVIEW_ENABLED=false` 重启下线。需要回滚代码时，恢复该次备份的 `app/main.py`、`app/config.py` 与 `.env`，移除该次新增的 `app/api/session_review.py` 和 `app/api/session_review.html` 后重启。恢复整个 `.env` 前先核对并保留发布后其他人的设置。验证 Swagger 和冻结接口清单仍一致。

2026-12-11 的选择性 SSH 发布保留了备份 `/opt/neckmon/.review-backup-20261211-043053`。现网名单仅 `neck-001`。只读现网核对查到一条此前的 bench 记录；设备当前离线。CodeArts 加测了未授权及公网 HTTP 请求不打开 SQL 会话，实际跑通四项；Codex 做了传输门禁、合成数据浏览器复验及 SSH 发布，最终五项答辩页回归和 150 项冻结契约通过。真实动作边界仍以[独立录制与标注](../姿态离线评估/README.md#第二次佩戴录制的验收)验收。

### 公共合成演示入口的准备

已有 Vue 个人页可构建成仅使用合成样例的静态页面。C 需先确认可发布的版本，当前工作区仍含 C 侧多处未提交改动。现版 `src/api.js` 将样例路径写为根路径 `/mock`，因此子目录发布时需由 C 根据 `import.meta.env.BASE_URL` 拼样例目录。由 C 确认改动后，以 `VITE_DEMO_MODE=true`、空 `VITE_API_BASE`、`vite build --base=/demo/` 生成构建包。

C 在浏览器验证个人/群体视图从 `/demo/mock/` 读取、页面标为合成演示、网络面板没有访问 `/api/v1/`。A 再把审过的纯静态包挂到现网新前缀 `/demo/`，仅映射构建文件，不复用受限答辩页的数据库查询入口，也不触发 DeepSeek。当前仅核对了方案与边界，未发布该 Vue 演示入口。

### ECS 上的 DeepSeek 单次验收证据

受保护答辩页的「ECS 上的 DeepSeek 验收」区域展示合成输入。规则计算 60 秒中 15 秒不良，占比 25%。2026-12-11 12:40:58（北京时间）ECS 调用官方 deepseek-flash 成功，HTTP 200。随后在同进程注入本地超时验证状态，故障示例没有发第二次模型请求。网页只读已发布的结果。它不会把上面的设备表当成模型输入。

授权的 A 可在仓库根用 `python -B 云端/deploy/deepseek_ecs_evidence.py _tmp/姿态离线评估/deepseek-ecs-evidence.json` 做一次新的合成验收。脚本从本机 `云端/.env` 仅取 DeepSeek 专用字段，通过已信任的 SSH 标准输入传给远端一次性进程。远端不写密钥，不把密钥放进应用运行环境或命令行。远端请求只指向官方 HTTPS，禁用代理和重定向。输出文件只有合成数字、状态、模型名称及已校验的固定建议文本。每次复跑实际消耗一次官方请求。

确认报告后，才可更新模板展示的证据。让 CodeArts 从仓库根执行 `python -B 云端/deploy/release_review_template.py`，脚本只处理当前这一次已审模板的授权基线与目标版本。它校验双端 SHA-256、备份旧模板、原子替换、复验公网门禁和本机健康，失败时还原，服务不重启。相同内容重复执行只复验。新版本模板需另行确定上版基线，不能覆盖未经确认的变更。

未来处理实际设备汇总时，先独立核对数据来源并取得该设备摘要外发授权，再沿用 `app/services/deepseek_advice.py` 的固定建议选择与严格结果校验。通过显式的管理员验收动作发送允许的汇总字段。现场测得的秒数与合成验收证据分别展示。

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
