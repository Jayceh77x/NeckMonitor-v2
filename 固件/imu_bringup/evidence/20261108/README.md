# 2026-11-08 面包板联调证据

这些文件是各次检查的结果快照，检查时间和记录数可能不同；持续运行后的数据库总量会继续变化。完整工作说明见 [B 工作日志](../../../日志-2026-11-08.md)。

| 文件 | 证明范围 |
|---|---|
| `iotda-telemetry-summary.json` | 真机采样节拍、一次属性上报及 MQTT ACK；不检查后端入库 |
| `iotda-shadow-validation.json` | 3 次设备影子响应与该真实报告的请求、设备、11 属性及事件时间一致；也可作为本地回放输入 |
| `saved-report-replay.json` | 历史真机报告回放到本地后端，核对实际 SQLite 与查询接口 |
| `frontend-browser-check.json` | 历史回放阶段桌面/手机尺寸的 49 项页面检查 |
| `live-first-insert.json` | 首批两条实时报告的实际数据库行和桥接状态，含一条历史回放 |
| `live-pipeline-browser-check.json` | 11 项持续 USB 联调检查，包含新报告入库后页面再次请求 API 的证据 |
| `live-restart-stale-check.json` | 停止转发后旧角度清空、队友页面可用、重启恢复新鲜角度 |
| `live-final-status.json` | 后续状态：共 8 条事件，含 1 条历史与 7 条实时；无重复、相邻实时报告间隔 65 秒 |
| `live-desktop.png` / `live-mobile.png` | 实时预览及原有个人看板的桌面/手机尺寸截图 |
| `frontend-729690d-live-check.json` | 同步 C 最新前端 `729690d` 后，基于隔离副本的 11 项实时检查再次通过 |
| `frontend-729690d-desktop.png` / `frontend-729690d-mobile.png` | 最新前端副本的桌面/手机尺寸截图 |
| `frontend-729690d-source-check.json` | 最新前端 24 个跟踪文件与 Git 版本完全一致，且隔离副本准备前后正式源码哈希未变 |
| `capture-synthetic-check.json` | 16 组离线影子重组与模拟串口检查 |
| `publish-verification.json` | 本轮发布前的编译、回归与暂存内容检查 |

页面截图和统计均为非佩戴 bench 测试，风险等级、佩戴次数、建议及角度测量精度尚未验收。手机检查使用浏览器视口，不表示已支持手机访问本机回环地址。IoTDA 公网 HTTP 转发未在本轮验证。

本目录保留精简结果与截图。设备密钥、热点密码、生成头、固件二进制、原始串口文件、数据库、依赖和浏览器临时目录保留在本机 D 盘，不随源码发布。`SHA256SUMS.json` 记录本目录结果文件的校验和；它用于核对文件内容，不替代重新运行检验。
