#!/usr/bin/env bash
# 一键启动依赖（本地 PostgreSQL + Redis），便于开发与测试
set -euo pipefail
cd "$(dirname "$0")/.."

docker compose -f deploy/docker-compose.yml up -d postgres redis
echo "等待 PostgreSQL / Redis 就绪..."
for _ in $(seq 1 30); do
  if docker compose -f deploy/docker-compose.yml exec -T postgres pg_isready -U "${OBS_POSTGRES_USER:-obs}" -d "${OBS_POSTGRES_DB:-obs}" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
docker compose -f deploy/docker-compose.yml ps postgres redis
