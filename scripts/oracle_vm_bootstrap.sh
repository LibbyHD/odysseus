#!/usr/bin/env bash
# One-shot bootstrap for Libby / Odysseus on Oracle Cloud Always Free Ubuntu 24.04 ARM64 (Toronto)
# Usage:
#   curl ... or run directly inside ~/libby after cloning the PRIVATE repo:
#   chmod +x scripts/oracle_vm_bootstrap.sh && ./scripts/oracle_vm_bootstrap.sh
set -euo pipefail

echo "=== [1/5] Updating Ubuntu 24.04 & installing Docker ==="
sudo apt-get update -y
sudo apt-get upgrade -y
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER"
fi

echo "=== [2/5] Installing Tailscale (for reaching home Mac BlueBubbles) ==="
if ! command -v tailscale >/dev/null 2>&1; then
  curl -fsSL https://tailscale.com/install.sh | sh
fi

echo "=== [3/5] Installing cloudflared (for Cloudflare Tunnel) ==="
if ! command -v cloudflared >/dev/null 2>&1; then
  sudo mkdir -p --mode=0755 /usr/share/keyrings
  curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | sudo tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null
  echo 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared noble main' | sudo tee /etc/apt/sources.list.d/cloudflared.list >/dev/null
  sudo apt-get update -y && sudo apt-get install -y cloudflared
fi

echo "=== [4/5] Preparing config/secrets.env & data directories ==="
mkdir -p config data/chroma logs
if [ ! -f config/secrets.env ]; then
  echo "NOTE: config/secrets.env does not exist yet!"
  echo "Copy your secrets file over via scp, then run:"
  echo "  chmod 600 config/secrets.env"
  echo "  docker compose -f docker-compose.oracle.yml up -d --build"
  exit 0
fi
chmod 600 config/secrets.env

echo "=== [5/5] Building & starting Libby + ChromaDB (localhost-only) ==="
sudo docker compose -f docker-compose.oracle.yml up -d --build
sleep 5
curl -fsS http://127.0.0.1:7000/login >/dev/null && echo "OK: Libby is responding on 127.0.0.1:7000"
echo "Next steps:"
echo "  1. Run 'sudo tailscale up' to join your Tailscale network."
echo "  2. Install your Cloudflare Tunnel connector token (Zero Trust -> Networks -> Tunnels)."
