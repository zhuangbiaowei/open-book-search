#!/usr/bin/env bash
# 一键启动本地依赖（PostgreSQL + Redis）。
#
# 行为：
# - 若容器已在运行，复用其已发布的端口；
# - 否则优先使用 OBS_POSTGRES_PORT / OBS_REDIS_PORT（默认 5432 / 6379），
#   端口被本机其他进程占用时自动尝试后续空闲端口（5433-5492 / 6380-6429）；
# - 把实际端口写入仓库根目录 .env（OBS_DATABASE_URL / OBS_REDIS_URL / 端口），
#   并让 deploy/.env 指向根 .env，使得：
#     · `uv run obs ...` / `uv run pytest ...` 自动读到正确连接串
#     * `docker compose -f deploy/docker-compose.yml ...` 使用相同端口映射
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
COMPOSE_FILE="deploy/docker-compose.yml"

is_port_free() {
  python3 - "$1" <<'PY'
import socket, sys
port = int(sys.argv[1])
try:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", port))
    s.close()
except OSError:
    sys.exit(1)
sys.exit(0)
PY
}

pick_port() {
  local preferred="$1" label="$2"
  if is_port_free "$preferred"; then
    echo "$preferred"
    return 0
  fi
  local port
  for port in $(seq $((preferred + 1)) $((preferred + 50))); do
    if is_port_free "$port"; then
      echo "  提示：$label 端口 $preferred 已被占用，自动改用 $port" >&2
      echo "$port"
      return 0
    fi
  done
  echo "错误：无法为 $label 找到可用端口（已尝试 $preferred-$((preferred + 50))）" >&2
  return 1
}

running_container() {
  docker compose -f "$COMPOSE_FILE" ps -q "$1" 2>/dev/null | head -1 || true
}

port_of_service() {
  local service="$1" target="$2"
  docker compose -f "$COMPOSE_FILE" port "$service" "$target" 2>/dev/null | tail -1 | sed 's/.*://' || true
}

# 清理上次启动失败遗留的未运行容器（保留 pgdata 数据卷）
for svc in postgres redis; do
  cid="$(running_container "$svc")"
  if [ -n "$cid" ]; then
    state="$(docker inspect -f '{{.State.Status}}' "$cid" 2>/dev/null || echo missing)"
    if [ "$state" != "running" ]; then
      echo "清理未运行的旧容器：$svc ($state)"
      docker rm -f "$cid" >/dev/null 2>&1 || true
    fi
  fi
done

# ---- 决定端口 ----
POSTGRES_CID="$(running_container postgres)"
REDIS_CID="$(running_container redis)"

DESIRED_POSTGRES="${OBS_POSTGRES_PORT:-5432}"
DESIRED_REDIS="${OBS_REDIS_PORT:-6379}"

if [ -n "$POSTGRES_CID" ]; then
  POSTGRES_PORT="$(port_of_service postgres 5432 || true)"
  [ -n "$POSTGRES_PORT" ] || POSTGRES_PORT="$DESIRED_POSTGRES"
else
  if [ -n "${OBS_POSTGRES_PORT:-}" ] && ! is_port_free "$OBS_POSTGRES_PORT"; then
    echo "错误：指定的 OBS_POSTGRES_PORT=$OBS_POSTGRES_PORT 已被占用，请换一个端口或取消该变量" >&2
    exit 1
  fi
  POSTGRES_PORT="$(pick_port "$DESIRED_POSTGRES" PostgreSQL)"
fi

if [ -n "$REDIS_CID" ]; then
  REDIS_PORT="$(port_of_service redis 6379 || true)"
  [ -n "$REDIS_PORT" ] || REDIS_PORT="$DESIRED_REDIS"
else
  if [ -n "${OBS_REDIS_PORT:-}" ] && ! is_port_free "$OBS_REDIS_PORT"; then
    echo "错误：指定的 OBS_REDIS_PORT=$OBS_REDIS_PORT 已被占用，请换一个端口或取消该变量" >&2
    exit 1
  fi
  REDIS_PORT="$(pick_port "$DESIRED_REDIS" Redis)"
fi

# ---- 写入 .env（保留已有配置，只更新连接相关键）----
if [ ! -f "$ROOT/.env" ]; then
  cp "$ROOT/.env.example" "$ROOT/.env"
  echo "已根据 .env.example 创建 .env"
fi

python3 - "$ROOT/.env" \
  "OBS_POSTGRES_PORT=$POSTGRES_PORT" \
  "OBS_REDIS_PORT=$REDIS_PORT" \
  "OBS_DATABASE_URL=postgresql+psycopg://obs:obs@localhost:${POSTGRES_PORT}/obs" \
  "OBS_REDIS_URL=redis://localhost:${REDIS_PORT}/0" <<'PY'
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
updates = dict(arg.split("=", 1) for arg in sys.argv[2:])
lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
out, seen = [], set()
for line in lines:
    match = re.match(r"^([A-Z0-9_]+)=", line)
    if match and match.group(1) in updates:
        key = match.group(1)
        out.append(f"{key}={updates[key]}")
        seen.add(key)
    else:
        out.append(line)
for key, value in updates.items():
    if key not in seen:
        out.append(f"{key}={value}")
path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY
ln -sfn ../.env "$ROOT/deploy/.env"

# ---- 启动容器（compose 读取根 .env 中的端口映射）----
docker compose --env-file "$ROOT/.env" -f "$COMPOSE_FILE" up -d postgres redis

# ---- 等待健康 ----
wait_healthy() {
  local service="$1" timeout="${2:-60}" waited=0 cid status
  while [ "$waited" -lt "$timeout" ]; do
    cid="$(docker compose --env-file "$ROOT/.env" -f "$COMPOSE_FILE" ps -q "$service" | head -1)"
    if [ -n "$cid" ]; then
      status="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$cid" 2>/dev/null || echo unknown)"
      if [ "$status" = "healthy" ] || [ "$status" = "running" ]; then
        return 0
      fi
    fi
    sleep 1
    waited=$((waited + 1))
  done
  echo "错误：$service 在 ${timeout}s 内未就绪，查看日志：docker compose --env-file .env -f $COMPOSE_FILE logs $service" >&2
  return 1
}

wait_healthy postgres 60
wait_healthy redis 30

echo
echo "依赖已就绪："
echo "  PostgreSQL → localhost:${POSTGRES_PORT}  (OBS_DATABASE_URL=postgresql+psycopg://obs:obs@localhost:${POSTGRES_PORT}/obs)"
echo "  Redis      → localhost:${REDIS_PORT}  (OBS_REDIS_URL=redis://localhost:${REDIS_PORT}/0)"
echo "已写入：.env（应用配置）；deploy/.env → ../.env（compose 端口映射）"
echo
echo "下一步："
echo "  uv sync --all-packages --python 3.13"
echo "  uv run obs db upgrade head"
echo "  uv run obs serve --port 8000"
