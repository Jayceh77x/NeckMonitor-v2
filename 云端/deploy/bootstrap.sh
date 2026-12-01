#!/usr/bin/env bash
# NeckMonitor 云端一键部署：Ubuntu 22.04 / 2C4G / 无 Docker / 幂等可重复执行
# 用法（root）：
#   export NECKMON_DB_PASSWORD='<仅字母数字，>=12位>'
#   bash 云端/deploy/bootstrap.sh
# 密码只从环境变量读取，脚本内没有任何硬编码密钥。
set -euo pipefail

log() { echo; echo "==== $* ===="; }

if [ "${EUID}" -ne 0 ]; then
  echo "请用 root 运行本脚本"; exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CLOUD_DIR="${REPO_ROOT}/云端"
APP_DIR=/opt/neckmon

if [ ! -f "${CLOUD_DIR}/app/main.py" ]; then
  echo "未找到 ${CLOUD_DIR}/app/main.py，请保持仓库目录结构后重试"; exit 1
fi
if [ -z "${NECKMON_DB_PASSWORD:-}" ]; then
  echo "必须先 export NECKMON_DB_PASSWORD=...（专用账号 neckmon 的密码，仅字母数字、>=12 位）"; exit 1
fi
if ! [[ "${NECKMON_DB_PASSWORD}" =~ ^[A-Za-z0-9]{12,}$ ]]; then
  echo "NECKMON_DB_PASSWORD 只允许字母数字且至少 12 位（避免 SQL/URL 转义问题）"; exit 1
fi

log "1/12 设置时区 Asia/Shanghai"
timedatectl set-timezone Asia/Shanghai

log "2/12 切换 apt 源到华为云镜像"
# mirrors.huaweicloud.com 在华为云 ECS 上走内网：同地域更快，且不计入本机"出云 0.8 元/GB"的公网流量费。
APT_SRC=/etc/apt/sources.list
if ! grep -q 'mirrors.huaweicloud.com' "${APT_SRC}"; then
  cp -n "${APT_SRC}" "${APT_SRC}.bak-neckmon"
  sed -i \
    -e 's|http://archive.ubuntu.com/ubuntu|http://mirrors.huaweicloud.com/ubuntu|g' \
    -e 's|http://security.ubuntu.com/ubuntu|http://mirrors.huaweicloud.com/ubuntu|g' \
    -e 's|http://cn.archive.ubuntu.com/ubuntu|http://mirrors.huaweicloud.com/ubuntu|g' \
    "${APT_SRC}"
fi
export DEBIAN_FRONTEND=noninteractive
apt-get update -y

log "3/12 安装系统依赖（不升级整个系统，避免无谓流量）"
apt-get install -y --no-install-recommends \
  mysql-server redis-server python3.10-venv python3-pip sqlite3 curl jq logrotate

log "4/12 配置 2 GiB swap（已存在则跳过）"
if ! swapon --show | grep -q '/swapfile'; then
  if [ ! -f /swapfile ]; then
    fallocate -l 2G /swapfile
    chmod 600 /swapfile
    mkswap /swapfile
  fi
  swapon /swapfile
fi
if ! grep -q '^/swapfile ' /etc/fstab; then
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

log "5/12 配置并启动 MySQL（仅 127.0.0.1，utf8mb4）"
cat > /etc/mysql/mysql.conf.d/zz-neckmon.cnf <<'EOF'
[mysqld]
bind-address=127.0.0.1
character-set-server=utf8mb4
collation-server=utf8mb4_unicode_ci
default-time-zone=+08:00
max_allowed_packet=64M
EOF
systemctl enable --now mysql
systemctl restart mysql

log "6/12 创建库 neckmon 与专用账号 neckmon（密码来自环境变量）"
mysql <<SQL
CREATE DATABASE IF NOT EXISTS neckmon CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'neckmon'@'localhost' IDENTIFIED BY '${NECKMON_DB_PASSWORD}';
ALTER USER 'neckmon'@'localhost' IDENTIFIED BY '${NECKMON_DB_PASSWORD}';
GRANT ALL PRIVILEGES ON neckmon.* TO 'neckmon'@'localhost';
FLUSH PRIVILEGES;
SQL

log "7/12 配置并启动 Redis（仅本机、128mb、allkeys-lru）"
REDIS_CONF=/etc/redis/redis.conf
sed -i -E 's/^bind .*/bind 127.0.0.1/' "${REDIS_CONF}"
sed -i -E 's/^#? *protected-mode .*/protected-mode yes/' "${REDIS_CONF}"
if grep -qE '^#? *maxmemory ' "${REDIS_CONF}"; then
  sed -i -E 's/^#? *maxmemory .*/maxmemory 128mb/' "${REDIS_CONF}"
else
  echo 'maxmemory 128mb' >> "${REDIS_CONF}"
fi
if grep -qE '^#? *maxmemory-policy ' "${REDIS_CONF}"; then
  sed -i -E 's/^#? *maxmemory-policy .*/maxmemory-policy allkeys-lru/' "${REDIS_CONF}"
else
  echo 'maxmemory-policy allkeys-lru' >> "${REDIS_CONF}"
fi
systemctl enable --now redis-server
systemctl restart redis-server

log "8/12 部署代码到 /opt/neckmon 并创建 Python venv"
mkdir -p "${APP_DIR}" /var/log/neckmon
rm -rf "${APP_DIR}/app"
cp -r "${CLOUD_DIR}/app" "${APP_DIR}/app"
cp "${CLOUD_DIR}/requirements.txt" "${APP_DIR}/requirements.txt"
python3 -m venv "${APP_DIR}/venv"
# PyPI 走华为云镜像，避免公网拉包慢/超流量
"${APP_DIR}/venv/bin/pip" install --no-cache-dir \
  -i https://repo.huaweicloud.com/repository/pypi/simple \
  -r "${APP_DIR}/requirements.txt"

log "9/12 执行 init_mysql.sql 建表（可重复执行）"
mysql < "${SCRIPT_DIR}/init_mysql.sql"

log "10/12 生成 /opt/neckmon/.env（不存在才生成）并 chmod 600"
if [ ! -f "${APP_DIR}/.env" ]; then
  cat > "${APP_DIR}/.env" <<EOF
APP_NAME=neck-monitor-cloud
ENV=prod
DATABASE_URL=mysql+pymysql://neckmon:${NECKMON_DB_PASSWORD}@127.0.0.1:3306/neckmon?charset=utf8mb4
REDIS_URL=redis://127.0.0.1:6379/0
REPORT_WINDOW_S=60
ONLINE_TTL_S=300
SESSION_TTL_S=21600
DEDUP_TTL_S=600
REPORT_CACHE_TTL_S=300
BASELINE_WINDOW_DAYS=14
ADVICE_PITCH_THRESHOLD=3000
EVENT_SPOOL_PATH=/opt/neckmon/queue_events.jsonl
QUEUE_REPLAY_INTERVAL_S=60
CORS_ORIGINS=*
EOF
fi
chmod 600 "${APP_DIR}/.env"

log "11/12 安装并启动 systemd 单元 + logrotate"
cp "${SCRIPT_DIR}/neckmon-api.service" /etc/systemd/system/neckmon-api.service
systemctl daemon-reload
systemctl enable neckmon-api
systemctl restart neckmon-api
cat > /etc/logrotate.d/neckmon <<'EOF'
/var/log/neckmon/*.log {
    daily
    rotate 7
    compress
    missingok
    notifempty
    copytruncate
}
EOF

log "12/12 自检并写入 versions.txt（材料逐数字溯源用）"
sleep 3
{
  echo "# NeckMonitor 部署自检 $(date -Iseconds)"
  echo "## uname -a"; uname -a
  echo "## python -V"; "${APP_DIR}/venv/bin/python" -V
  echo "## mysql --version"; mysql --version
  echo "## redis-server --version"; redis-server --version
  echo "## systemctl is-active neckmon-api"; systemctl is-active neckmon-api || true
  echo "## 本机 /docs HTTP 状态"; curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/docs || true
} | tee "${SCRIPT_DIR}/versions.txt"

echo
if systemctl is-active --quiet neckmon-api; then
  echo "部署完成，neckmon-api 处于 active。公网验收： http://115.175.44.10:8080/docs"
else
  echo "!! neckmon-api 未处于 active，部署未成功，请排查："
  echo "   systemctl status neckmon-api --no-pager -l"
  echo "   tail -n 80 /var/log/neckmon/api.error.log"
  exit 1
fi