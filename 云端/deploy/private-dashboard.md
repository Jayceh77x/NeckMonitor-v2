# 受保护生产看板

生产看板使用独立的 FastAPI 服务。ECS 监听 127.0.0.1:8081，通过既有 SSH 配置转发至本机 127.0.0.1:8804。设备上报继续由原服务处理。

1. 在前端目录设置 `VITE_API_BASE=/review/dashboard`、`VITE_DEVICE_ID` 为授权设备及 `VITE_DEMO_MODE=false`，清空 `VITE_REPORT_DATE`。运行 `npm run build -- --outDir <独立产物路径>` 后将 `public/favicon.svg` 复制到产物根目录。将产物放入 ECS 新发布目录的 `dashboard/`。同目录复制 `云端/app/` 以及 `deploy/private_dashboard.py`。将 `/opt/neckmon-ai/current` 指向这一发布目录，保留此前版本便于回滚。
2. 创建 root 专用的 `/etc/neckmon-ai`，目录权限 0700，源凭据文件权限 0600。`mysql.json` 由操作者安全写入含 `user` 与 `password` 的 JSON，MySQL 账号仅授权读取 `posture_event` 使用的列，具体列见 `private_dashboard.py` 的 `COLS`。文件 `review` 保存已有受保护复核入口使用的密码。
3. 写入 `/etc/neckmon-ai/service.env`，其中 `NECKMON_DASHBOARD_DEVICE` 是授权设备 ID，`NECKMON_MYSQL_DATABASE` 缺省为 `neckmon`。将 `neckmon-ai.service` 安装到 systemd。确认其中 Python 虚拟环境与现有依赖安装路径一致，然后执行 `systemctl daemon-reload` 和 `systemctl enable --now neckmon-ai`。
4. 如需启用 DeepSeek，使用安全渠道将团队获准使用的密钥配置为独立凭据 `/etc/neckmon-ai/deepseek`，在该单元 drop-in 的 `[Service]` 下增加 `LoadCredential=deepseek:/etc/neckmon-ai/deepseek`，并为 `NECKMON_VERIFIED_FIRMWARE` 设置逗号分隔的已核验真实固件清单。另设 `NECKMON_AUTOMATIC_MODEL=1` 才启用自动真实模型。重载并重启该独立单元。
5. 通过前端正式入口脚本创建 SSH 隧道，访问 `/review/dashboard/`。匿名访问应收到 401 和 `X-Neckmon-Service: production-dashboard`。认证后检查日报、报告列表、复核证据桥和同源手动分析。验收运行日志只应记录模型名、HTTP 状态和 token 用量。

每设备每日最多 30 次真实调用，自动异常最多每小时 2 次。自动调度以进程启动时间作水位，重启期间的旧触发不补跑。生产 MySQL 仅读取，SQLite 数据源和结果库由独立单元持有。MySQL 同步面向追加上报，历史修改、删除和按期限清理需要单独操作。

回滚模型可移除可选的凭据 drop-in，再重载并重启独立单元。回滚看板版本需恢复 `current` 的上一个目标。停用新增看板可执行 `systemctl disable --now neckmon-ai`。已有主服务和状态库可保留。
