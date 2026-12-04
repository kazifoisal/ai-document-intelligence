#!/usr/bin/env bash
set -euo pipefail

if [[ -f ".env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source ".env"
  set +a
fi

API_PORT="${API_PORT:-8000}"
FRONTEND_PORT="${FRONTEND_PORT:-5173}"
POSTGRES_USER="${POSTGRES_USER:-docintel}"
POSTGRES_DB="${POSTGRES_DB:-docintel}"
ADMINER_PORT="${ADMINER_PORT:-8080}"
FLOWER_PORT="${FLOWER_PORT:-5555}"
REDISINSIGHT_PORT="${REDISINSIGHT_PORT:-5540}"

if [[ -x "backend/.venv/bin/python" ]]; then
  PYTHON_BIN="backend/.venv/bin/python"
else
  PYTHON_BIN="python3"
fi

echo "==> Checking PostgreSQL readiness..."
docker compose exec -T postgres pg_isready -U "${POSTGRES_USER}" -d "${POSTGRES_DB}"

echo "==> Verifying pgvector extension and Alembic head..."
docker compose exec -T postgres psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -tAc \
  "SELECT extname FROM pg_extension WHERE extname = 'vector';" | grep -qx "vector"
docker compose exec -T api alembic current | grep -q "(head)"

echo "==> Checking Redis PING..."
docker compose exec -T redis redis-cli ping | grep -qx "PONG"

echo "==> Checking Backend API /api/v1/health (http://localhost:${API_PORT}/api/v1/health)..."
API_HEALTH="$(curl -fsS "http://localhost:${API_PORT}/api/v1/health")"
echo "    Response: ${API_HEALTH}"
echo "${API_HEALTH}" | grep -q '"status":"ok"'

echo "==> Checking Celery worker ping..."
docker compose exec -T worker celery -A app.worker.celery_app inspect ping --timeout 5

echo "==> Checking Frontend /healthz and /api/api/v1/health proxy..."
curl -fsS "http://localhost:${FRONTEND_PORT}/healthz" | grep -qx "ok"
curl -fsS "http://localhost:${FRONTEND_PORT}/api/api/v1/health" | grep -q '"status":"ok"'

echo "==> Checking JWT auth enforcement on /api/v1/documents..."
UNAUTH_CODE="$(curl -s -o /dev/null -w "%{http_code}" "http://localhost:${API_PORT}/api/v1/documents")"
if [[ "${UNAUTH_CODE}" != "401" ]]; then
  echo "Expected HTTP 401 for unauthenticated GET /api/v1/documents, got ${UNAUTH_CODE}" >&2
  exit 1
fi

if docker compose --profile dev ps --status running --services | grep -qx "adminer"; then
  echo "==> Checking dev-profile inspection tools (Adminer, Flower, RedisInsight)..."
  curl -fsS "http://localhost:${ADMINER_PORT}/" >/dev/null
  curl -fsS "http://localhost:${FLOWER_PORT}/healthcheck" >/dev/null
  curl -fsS "http://localhost:${REDISINSIGHT_PORT}/api/health" >/dev/null
  echo "    Dev inspection tools healthy."
fi

echo "==> Uploading all /samples documents through /api/v1 and verifying results..."
if [[ -x "backend/.venv/bin/python" ]]; then
  "backend/.venv/bin/python" scripts/smoke_test.py "$@"
elif python3 -c "import httpx" >/dev/null 2>&1; then
  python3 scripts/smoke_test.py "$@"
else
  docker compose exec -T -e DOCINTEL_API_URL=http://127.0.0.1:8000 api \
    python /scripts/smoke_test.py --samples /samples "$@"
fi
echo "ALL SMOKE CHECKS PASSED."
