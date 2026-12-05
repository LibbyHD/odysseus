#!/bin/bash
# LibbyHostSetup.sh: Mac counterpart of LibbyHostSetup.ps1.
# *** UNTESTED: written 2026-12-04 and never run for real. Try --dry-run first. ***
#
# Safe to run again (each step checks first). Hidden: everything runs as LaunchAgents, no Terminal windows.
#   1. checks RAM and disk
#   2. installs Ollama if missing (official installer from ollama.com, needs Homebrew or the .app)
#   3. sets OLLAMA_MODELS to ~/ollama_models
#   4. LaunchAgent org.libbyhd.ollama-serve (runs `ollama serve` at login, keeps it alive)
#   5. pulls a model sized to RAM (<10 GB qwen2.5:1.5b, 10-20 GB qwen2.5:3b, more qwen3:8b)
#   6. self-test: Ollama answers
# The model router / nightly check live on the Windows Libby hub (Toshiba). This Mac is a client.
# No secrets in this file. The Gemini key is never handled here.
#
# Usage: bash LibbyHostSetup.sh [--dry-run] [--uninstall] [--remove-models] [--model NAME]
set -euo pipefail

DRY=0; UNINSTALL=0; RMMODELS=0; MODEL=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --uninstall) UNINSTALL=1 ;;
    --remove-models) RMMODELS=1 ;;
    --model) MODEL="$2"; shift ;;
    *) echo "unknown option $1"; exit 2 ;;
  esac; shift
done

STATE_DIR="$HOME/Library/Application Support/LibbySetup"
LOG="$STATE_DIR/setup.log"
MODELS_DIR="$HOME/ollama_models"
LABEL="org.libbyhd.ollama-serve"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
API="http://127.0.0.1:11434"

log() { echo "$(date +%FT%T) $*"; [ $DRY -eq 1 ] || { mkdir -p "$STATE_DIR"; echo "$(date +%FT%T) $*" >> "$LOG"; }; }
step() { local what="$1"; shift; if [ $DRY -eq 1 ]; then echo "  [dry-run] would: $what"; else log "DO: $what"; "$@"; fi; }
up() { curl -s -m 3 "$API/api/version" >/dev/null 2>&1; }
OLLAMA_BIN="$(command -v ollama || true)"; [ -z "$OLLAMA_BIN" ] && [ -x /usr/local/bin/ollama ] && OLLAMA_BIN=/usr/local/bin/ollama

echo "LibbyHostSetup.sh (UNTESTED)  host=$(hostname)  dry-run=$DRY  uninstall=$UNINSTALL"

if [ $UNINSTALL -eq 1 ]; then
  if [ -f "$PLIST" ]; then
    step "unload and remove $LABEL" bash -c "launchctl bootout gui/$(id -u) '$PLIST' 2>/dev/null || true; rm -f '$PLIST'"
  fi
  [ $RMMODELS -eq 1 ] && [ -d "$MODELS_DIR" ] && step "remove $MODELS_DIR" rm -rf "$MODELS_DIR"
  echo "UNINSTALLED (Ollama itself left installed)"; exit 0
fi

RAM_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
FREE_GB=$(df -g "$HOME" | awk 'NR==2 {print $4}')
echo "Checks: RAM=${RAM_GB} GB, free disk=${FREE_GB} GB"
[ "$FREE_GB" -lt 8 ] && echo "Problem: only ${FREE_GB} GB free (need about 8 GB)"
if [ -z "$MODEL" ]; then
  if [ "$RAM_GB" -lt 10 ]; then MODEL=qwen2.5:1.5b; elif [ "$RAM_GB" -le 20 ]; then MODEL=qwen2.5:3b; else MODEL=qwen3:8b; fi
fi
echo "Model for this machine: $MODEL"

if [ -z "$OLLAMA_BIN" ]; then
  if command -v brew >/dev/null; then step "install Ollama with Homebrew" brew install ollama
  else echo "Problem: Ollama missing and no Homebrew. Install it from https://ollama.com/download (Mac), then re-run."; exit 1; fi
  OLLAMA_BIN="$(command -v ollama)"
else echo "Ollama present: $OLLAMA_BIN"; fi

step "create $MODELS_DIR" mkdir -p "$MODELS_DIR"

PLIST_TEXT="<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">
<plist version=\"1.0\"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$OLLAMA_BIN</string><string>serve</string></array>
  <key>EnvironmentVariables</key><dict>
    <key>OLLAMA_MODELS</key><string>$MODELS_DIR</string>
    <key>OLLAMA_KEEP_ALIVE</key><string>5m</string>
  </dict>
  <key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/tmp/ollama-serve.log</string>
  <key>StandardErrorPath</key><string>/tmp/ollama-serve.log</string>
</dict></plist>"
if [ ! -f "$PLIST" ] || [ "$(cat "$PLIST")" != "$PLIST_TEXT" ]; then
  step "write LaunchAgent $LABEL" bash -c "printf '%s' \"\$0\" > '$PLIST'" "$PLIST_TEXT"
fi
if launchctl list | grep -q "$LABEL"; then echo "LaunchAgent $LABEL loaded: ok"
elif up; then echo "Note: another Ollama is already serving on 11434 (e.g. com.libby.ollama-server); not loading a second one."
else step "load LaunchAgent $LABEL" launchctl bootstrap "gui/$(id -u)" "$PLIST"; fi

if [ $DRY -eq 0 ]; then for i in $(seq 1 40); do up && break; sleep 1; done; fi
if curl -s -m 10 "$API/api/tags" 2>/dev/null | grep -q "\"$MODEL\""; then echo "Model $MODEL present: ok"
else step "pull $MODEL" curl -s -m 3600 "$API/api/pull" -d "{\"model\":\"$MODEL\",\"stream\":false}"; fi

if [ $DRY -eq 1 ]; then echo "DRY RUN finished: nothing was changed."; exit 0; fi
if up && curl -s -m 600 "$API/api/chat" -d "{\"model\":\"$MODEL\",\"stream\":false,\"messages\":[{\"role\":\"user\",\"content\":\"Reply OK\"}]}" | grep -q '"done":true'; then
  log "READY ($MODEL)"; echo "READY: $(hostname) runs $MODEL"
else log "FAILED: Ollama did not answer"; echo "FAILED: Ollama did not answer. Log: $LOG"; exit 1; fi
