#!/usr/bin/env bash
# 本地/CI 运行 Web E2E（Playwright）：
# 1) 使用独立数据库 obs_e2e（自动创建并迁移）
# 2) 写入确定性种子数据 + 本地 Swarmholler 夹具（tests/e2e-config 禁用外部网络，不访问外网）
# 3) 启动 API（8001）与 Web（3100）并运行主路径 + 下载按钮回归用例
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"

# 通过应用配置读取数据库连接串（避免直接 source .env 时 JSON 值被 shell 破坏）
BASE_DB_URL="$(.venv/bin/python - <<'PY'
from obs_api.settings import Settings
print(Settings().database_url)
PY
)"
E2E_DB_URL="$(.venv/bin/python - "$BASE_DB_URL" <<'PY'
import sys
from sqlalchemy.engine import make_url
url = make_url(sys.argv[1]).set(database="obs_e2e")
print(url.render_as_string(hide_password=False))
PY
)"
API_PORT="${E2E_API_PORT:-8001}"
WEB_PORT="${E2E_WEB_PORT:-3100}"

.venv/bin/python scripts/ensure_db.py "$BASE_DB_URL" obs_e2e

export OBS_DATABASE_URL="$E2E_DB_URL"
export OBS_REDIS_URL="redis://127.0.0.1:1/0"
export OBS_CONFIG_DIR="$ROOT/tests/e2e-config"
export OBS_MODE="private"
# 本地 Swarmholler 夹具目录与假 CLI 调用日志：供 API 连接器/下载服务与 Playwright 用例共享
export OBS_E2E_SWARMHOLLER_DIR="$ROOT/tests/.e2e-swarmholler"
export OBS_E2E_CLI_LOG="$OBS_E2E_SWARMHOLLER_DIR/cli-invocations.jsonl"

.venv/bin/obs db upgrade head >/dev/null
.venv/bin/python scripts/seed_e2e.py

cleanup() {
  [ -n "${API_PID:-}" ] && kill "$API_PID" 2>/dev/null || true
  [ -n "${WEB_PID:-}" ] && kill "$WEB_PID" 2>/dev/null || true
}
trap cleanup EXIT

.venv/bin/uvicorn obs_api.main:app --host 127.0.0.1 --port "$API_PORT" >/tmp/obs_e2e_api.log 2>&1 &
API_PID=$!

if [ ! -d apps/web/.next ]; then
  (cd apps/web && npm run build >/tmp/obs_e2e_web_build.log 2>&1)
fi
(
  cd apps/web
  OBS_API_INTERNAL_URL="http://127.0.0.1:${API_PORT}" NEXT_TELEMETRY_DISABLED=1 \
    npx next start -p "$WEB_PORT" >/tmp/obs_e2e_web.log 2>&1
) &
WEB_PID=$!

for _ in $(seq 1 30); do
  if curl -sf "http://127.0.0.1:${API_PORT}/healthz" >/dev/null 2>&1 && \
     curl -sf "http://127.0.0.1:${WEB_PORT}/" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

cd apps/web
E2E_BASE_URL="http://127.0.0.1:${WEB_PORT}" npx playwright test "$@"
