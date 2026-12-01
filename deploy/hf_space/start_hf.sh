#!/usr/bin/env bash
set -euo pipefail

mkdir -p /app/data/chroma /app/logs /app/services/cache/search

# If CF_TUNNEL_TOKEN is configured in HF Space Secrets, start outbound Cloudflare Tunnel
# (exposes Libby privately at your libbyhd.org hostname behind Cloudflare Access 2FA)
if [ -n "${CF_TUNNEL_TOKEN:-}" ]; then
  echo "[hf-boot] Starting outbound Cloudflare Tunnel..."
  cloudflared tunnel --no-autoupdate run --token "${CF_TUNNEL_TOKEN}" >/app/logs/cloudflared.log 2>&1 &
fi

echo "[hf-boot] Starting LibbyHD FastAPI on port ${APP_PORT:-7860}..."
exec uvicorn app:app --host 0.0.0.0 --port "${APP_PORT:-7860}"
