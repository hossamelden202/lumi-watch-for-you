#!/usr/bin/env bash
# Lumi launcher: asks how Lumi should think, remembers your answer, and starts Docker.
#
#   ./start.sh                  ask me (menu)
#   ./start.sh remote [link]    remote GPU (Kaggle / Colab / cloud)      <- default
#   ./start.sh <key>            a local model from the list below, e.g.  ./start.sh 3b
#   ./start.sh ollama:NAME      any Ollama model, e.g.  ./start.sh ollama:llama3.2:3b
#
# ===== ADD YOUR OWN MODELS HERE ==============================================================
# One line per model:  "key|ollama-model-name|label|note|download size"
#   key   = what you type after ./start.sh   (must be unique, no spaces)
#   model = exact name from https://ollama.com/library  (e.g. llama3.2:3b, mistral:7b, qwen2.5:7b)
# The menu below builds itself from this list. Order = menu order (remote is always number 1).
MODELS=(
  "3b|qwen2.5:3b|Qwen 2.5 3B|balanced default, decent Arabic|~1.9 GB"
  "1b|gemma3:1b|Gemma 3 1B|smallest and fastest, weaker (esp. Arabic)|~0.8 GB"
  "4b|gemma3:4b|Gemma 3 4B|better Arabic, still light|~3.3 GB"
  "7b|qwen2.5:7b|Qwen 2.5 7B|smartest here, wants 8 GB+ RAM|~4.7 GB"
)
# =============================================================================================
set -u
cd "$(dirname "$0")"
ENV_FILE=".env"

get() { [ -f "$ENV_FILE" ] && grep -E "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2- || true; }
put() {
  touch "$ENV_FILE"
  { grep -vE "^$1=" "$ENV_FILE" || true; echo "$1=$2"; } > "$ENV_FILE.tmp" && mv "$ENV_FILE.tmp" "$ENV_FILE"
}
ask() { local a=""; read -r -p "$1" a || true; printf '%s' "$a"; }
field() { printf '%s' "$1" | cut -d'|' -f"$2"; }

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker isn't installed (or not in PATH). Install Docker first: https://docs.docker.com/get-docker/"; exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "Docker isn't reachable. Start Docker (Desktop or the service). On Linux you may need to be in the docker group:"
  echo "    sudo usermod -aG docker \$USER && newgrp docker      (or run this script with sudo)"; exit 1
fi

# keep ./data owned by you (not root), and make sure the folders exist
mkdir -p data/library data/tmp 2>/dev/null || true
if [ ! -w data ]; then
  echo "  ./data isn't writable by you (an earlier run made it root-owned). Fix it once with:"
  echo "      sudo chown -R \$USER:\$(id -gn) data"
  exit 1
fi
put LUMI_UID "$(id -u)"
put LUMI_GID "$(id -g)"

choice="${1:-}"
if [ -z "$choice" ]; then
  last="$(get LUMI_CHOICE)"; last="${last:-remote}"
  echo
  echo "  Lumi - how should I think this time?"
  echo
  echo "   1) Remote GPU            Kaggle / Colab / cloud link. Nothing heavy downloaded here."
  n=2; defnum=1
  [ "$last" = remote ] && defnum=1
  for m in "${MODELS[@]}"; do
    printf "   %d) Ollama %-14s %s  (%s)\n" "$n" "$(field "$m" 2)" "$(field "$m" 4)" "$(field "$m" 5)"
    [ "$(field "$m" 1)" = "$last" ] && defnum=$n
    n=$((n+1))
  done
  echo
  pick="$(ask "  Type a number and press Enter [$defnum]: ")"
  pick="${pick:-$defnum}"
  if [ "$pick" = 1 ]; then
    choice=remote
  elif [[ "$pick" =~ ^[0-9]+$ ]] && [ "$pick" -ge 2 ] && [ "$pick" -le $(( ${#MODELS[@]} + 1 )) ]; then
    choice="$(field "${MODELS[$((pick-2))]}" 1)"
  else
    echo "  I didn't understand '$pick'."; exit 1
  fi
fi

mode=""; model=""; key=""
if [ "$choice" = remote ]; then
  mode=remote; key=remote; model="$(get LUMI_MODEL)"; model="${model:-qwen2.5:3b}"
elif [[ "$choice" == ollama:* ]]; then
  mode=local; model="${choice#ollama:}"; key="custom"
else
  for m in "${MODELS[@]}"; do
    if [ "$(field "$m" 1)" = "$choice" ]; then mode=local; model="$(field "$m" 2)"; key="$choice"; fi
  done
fi
if [ -z "$mode" ]; then
  echo "Unknown option '$choice'. Use: remote | ollama:NAME | one of: $(for m in "${MODELS[@]}"; do printf '%s ' "$(field "$m" 1)"; done)"; exit 1
fi

link=""
if [ "$mode" = remote ]; then
  saved="$(get LUMI_REMOTE_URL)"
  link="${2:-}"
  if [ -z "$link" ]; then
    echo
    echo "  Paste the link your notebook printed (like https://something.trycloudflare.com)."
    [ -n "$saved" ] && echo "  Press Enter to keep: $saved"
    [ -z "$saved" ] && echo "  Or press Enter to add it later inside the app (it will show you how)."
    link="$(ask "  Link: ")"
  fi
  link="${link:-$saved}"
  put LUMI_REMOTE_URL "$link"
  put COMPOSE_PROFILES ""
else
  put COMPOSE_PROFILES "ollama"
fi
put LUMI_MODE "$mode"
put LUMI_MODEL "$model"
put LUMI_CHOICE "$key"

echo
if [ "$mode" = remote ]; then
  docker compose --profile ollama stop ollama >/dev/null 2>&1 || true     # leave the heavy container off
  echo "  Starting Lumi with a remote GPU..."
else
  echo "  Starting Lumi with Ollama ($model). The first run downloads the model; the app shows progress."
fi
docker compose up -d --build || { echo; echo "  Docker couldn't start Lumi. Run 'docker compose logs' to see why."; exit 1; }

port="$(get LUMI_PORT)"; port="${port:-8080}"
echo
echo "  Lumi is up:  http://localhost:$port"
[ "$mode" = remote ] && [ -z "$link" ] && echo "  (A panel will open in the app and show the 4 steps to get a free GPU.)"
echo "  Logs: docker compose logs -f lumi      Stop: docker compose --profile ollama down"
