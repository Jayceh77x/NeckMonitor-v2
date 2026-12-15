#!/usr/bin/env bash
# Ubuntu 22.04 ECS. Run as root in a maintenance window.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLOUD_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
APP_DIR=/opt/neckmon
UNIT=/etc/systemd/system/neckmon-api.service
SERVICE=neckmon-api
STATE_DIR=/var/lib/neckmon
ENV_FILE="${APP_DIR}/.env"
old_active=0
if systemctl is-active --quiet "${SERVICE}"; then old_active=1; fi

if [[ "${EUID}" != 0 ]]; then
    echo "请用 root 运行部署脚本" >&2
    exit 1
fi

umask 022
exec 9>/run/lock/neckmon-deploy.lock
flock -n 9 || { echo "另一项 NeckMonitor 部署正在执行" >&2; exit 1; }
install -d -m 0755 "${APP_DIR}/releases"
if [[ ! -f "${ENV_FILE}" && ! "${NECKMON_DB_PASSWORD:-}" =~ ^[a-zA-Z0-9]{12,}$ ]]; then
    echo "首次部署需要 NECKMON_DB_PASSWORD（至少 12 位字母数字）" >&2
    exit 1
fi
if [[ -f "${ENV_FILE}" ]] && [[ "$(stat -c '%u:%a' "${ENV_FILE}")" != "0:600" ]]; then
    echo "现有 .env 必须由 root 持有且权限为 600" >&2
    exit 1
fi

export DEBIAN_FRONTEND=noninteractive
if ! command -v mysql >/dev/null || ! command -v redis-cli >/dev/null || ! command -v curl >/dev/null; then
    apt-get update
    apt-get install -y --no-install-recommends mysql-server redis-server python3-venv curl
fi
systemctl start mysql redis-server

if ! id neckmon >/dev/null 2>&1; then
    useradd --system --user-group --home-dir "${STATE_DIR}" --no-create-home --shell /usr/sbin/nologin neckmon
fi
install -d -m 0700 -o neckmon -g neckmon "${STATE_DIR}"
install -d -m 0755 /etc/systemd/journald@neckmon.conf.d
install -m 0644 "${SCRIPT_DIR}/journald-neckmon.conf" /etc/systemd/journald@neckmon.conf.d/limits.conf

release="$(mktemp -d "${APP_DIR}/releases/$(date +%Y%m%d%H%M%S)-XXXXXXXX")"
chmod 0755 "${release}"
cp -r "${CLOUD_DIR}/app" "${release}/app"
python3 -m venv "${release}/venv"
"${release}/venv/bin/pip" install --disable-pip-version-check --no-cache-dir \
    -i https://repo.huaweicloud.com/repository/pypi/simple -r "${CLOUD_DIR}/requirements.txt"

if [[ ! -f "${ENV_FILE}" ]]; then
    # Never rotate an existing account or replace an existing environment file.
    mysql <<SQL
CREATE DATABASE IF NOT EXISTS neckmon CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'neckmon'@'localhost' IDENTIFIED BY '${NECKMON_DB_PASSWORD}';
GRANT SELECT, INSERT, UPDATE, DELETE ON neckmon.* TO 'neckmon'@'localhost';
SQL
    (umask 077; cat >"${ENV_FILE}" <<EOF
ENV=prod
DATABASE_URL=mysql+pymysql://neckmon:${NECKMON_DB_PASSWORD}@127.0.0.1:3306/neckmon?charset=utf8mb4
REDIS_URL=redis://127.0.0.1:6379/0
EVENT_SPOOL_PATH=/var/lib/neckmon/queue_events.jsonl
QUEUE_REPLAY_INTERVAL_S=60
CORS_ORIGINS=
EOF
    )
fi
"${release}/venv/bin/python" - "${ENV_FILE}" "${old_active}" <<'PY'
import json
import os
import sys
from dotenv import dotenv_values
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

config = dotenv_values(sys.argv[1])
configured = os.environ.get("NECKMON_DB_PASSWORD")
if sys.argv[2] == "1":
    callback = config.get("IOTDA_CALLBACK_TOKEN") or ""
    ids = [value.strip() for value in (config.get("IOTDA_ALLOWED_DEVICES") or "").split(",") if value.strip()]
    try:
        grants = json.loads(config.get("API_DEVICE_TOKENS") or "{}")
    except ValueError:
        grants = {}
    def valid_token(value):
        return isinstance(value, str) and len(value) >= 32 and value.isascii() and not any(ch.isspace() for ch in value)
    if (not valid_token(callback) or not ids or not isinstance(grants, dict) or
            not any(valid_token(token) and isinstance(scope, list) and scope
                    and all(isinstance(v, str) and v for v in scope)
                    for token, scope in grants.items())):
        sys.exit("活跃服务升级前须先配齐 IoTDA 回调令牌、设备名单和核心 API 设备授权。")
    if os.environ.get("NECKMON_TLS_READY") != "1":
        sys.exit("请先完成 HTTPS 代理与 IoTDA 回调切换预检，再在维护窗口设置 NECKMON_TLS_READY=1。")
try:
    url = make_url(config["DATABASE_URL"])
    if (url.get_backend_name(), url.host, url.database) != ("mysql", "127.0.0.1", "neckmon"):
        raise ValueError("unexpected DB target")
    if configured and configured != url.password:
        sys.exit("密码与现有 .env 不一致。部署未轮换口令。")
    spool = config.get("EVENT_SPOOL_PATH", "")
    if spool not in ("", "./queue_events.jsonl", "/opt/neckmon/queue_events.jsonl",
                     "/var/lib/neckmon/queue_events.jsonl"):
        sys.exit("请在维护窗口确认自定义 spool 已迁移，再把 .env 路径设为 /var/lib/neckmon/queue_events.jsonl。")
    with create_engine(url, connect_args={"connect_timeout": 3}).connect() as conn:
        conn.execute(text("SELECT 1"))
except Exception:
    sys.exit("现有 DATABASE_URL 无法连接本机 neckmon 库，请检查配置和口令。")
PY

# Refresh the server's live policy before starting the upgraded single writer.
# The persistent setting is written by CONFIG REWRITE using Redis's own config.
redis-cli CONFIG SET maxmemory-policy volatile-lru | grep -qx OK
redis-cli CONFIG REWRITE | grep -qx OK

migration=(env -u NECKMON_MIGRATION_DSN "PYTHONPATH=${release}" "${release}/venv/bin/python"
           "${SCRIPT_DIR}/migrate_001_event_identity.py")
mysql < "${SCRIPT_DIR}/init_mysql.sql"
plan="$("${migration[@]}")"
printf '%s\n' "${plan}"

old_target="$(readlink "${APP_DIR}/current" || true)"
if [[ -e "${APP_DIR}/current" && -z "${old_target}" ]]; then
    echo "current 必须为发布软链接" >&2
    exit 1
fi
if [[ -f "${UNIT}" ]]; then
    install -m 0600 "${UNIT}" "${release}/previous.service"
fi
previous_enabled=0
if systemctl is-enabled --quiet "${SERVICE}"; then previous_enabled=1; fi
activated=0

switch_to() {
    ln -s "$1" "${APP_DIR}/.current.$$"
    mv -Tf "${APP_DIR}/.current.$$" "${APP_DIR}/current"
}

rollback() {
    local status=$?
    if [[ "${status}" != 0 ]]; then
        set +e
        echo "发布失败，恢复原服务和代码指针，保留备份与迁移记录。" >&2
        if [[ "${activated}" == 1 ]]; then
            systemctl stop "${SERVICE}"
            if [[ -n "${old_target}" ]]; then switch_to "${old_target}"; else unlink "${APP_DIR}/current"; fi
            if [[ -f "${release}/previous.service" ]]; then
                install -m 0644 "${release}/previous.service" "${UNIT}"
            else
                systemctl disable "${SERVICE}"
                unlink "${UNIT}"
            fi
            systemctl daemon-reload
            if [[ "${previous_enabled}" == 0 && -f "${UNIT}" ]]; then
                systemctl disable "${SERVICE}"
            fi
        fi
        if [[ "${old_active}" == 1 ]]; then systemctl start "${SERVICE}"; fi
    fi
}
trap rollback EXIT
if [[ "${old_active}" == 1 ]]; then systemctl stop "${SERVICE}"; fi
for old_spool in "${APP_DIR}/queue_events.jsonl" "${APP_DIR}/queue_events.jsonl.pending"; do
    if [[ -s "${old_spool}" ]]; then
        echo "旧 spool 仍有待处理事件，请先重放并验收再切换路径。" >&2
        exit 1
    fi
done
if grep -q '^ALTER TABLE ' <<<"${plan}"; then
    (umask 077; mysqldump --single-transaction --no-tablespaces --databases neckmon > "${release}/pre-migration.sql")
fi
"${migration[@]}" --apply

activated=1
switch_to "${release}"
install -m 0644 "${SCRIPT_DIR}/neckmon-api.service" "${UNIT}"
systemctl daemon-reload
systemctl restart "${SERVICE}"
ready=0
for _ in {1..20}; do
    if curl --fail --silent --max-time 2 http://127.0.0.1:8080/healthz >/dev/null; then
        ready=1
        break
    fi
    sleep 1
done
if [[ "${ready}" != 1 ]] || ! systemctl is-active --quiet "${SERVICE}"; then
    echo "本机 /healthz 或 systemd 验收失败" >&2
    exit 1
fi
systemctl enable "${SERVICE}"
echo "本机服务与数据库就绪。${release}"
if [[ "${old_active}" == 0 ]]; then
    echo "首装需配置 API/IoTDA 凭据和 HTTPS，随后再验收业务请求。"
fi
