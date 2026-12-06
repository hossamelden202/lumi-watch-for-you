#!/usr/bin/env bash
# Lumi launcher: asks how Lumi should think, remembers your answer, and starts Docker.
#   ./start.sh                 ask me
#   ./start.sh remote [link]   remote GPU (Kaggle / Colab / cloud)      <- default
#   ./start.sh 3b              Ollama + qwen2.5:3b on this computer
#   ./start.sh 1b              Ollama + gemma3:1b on this computer
#   ./start.sh ollama:NAME     Ollama + any model, e.g. ollama:gemma3:4b
set -u
cd "$(dirname "$0")"
ENV_FILE=".env"

get() { [ -f "$ENV_FILE" ] && grep -E "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2- || true; }
put() {
  touch "$ENV_FILE"
  { grep -vE "^$1=" "$ENV_FILE" || true; echo "$1=$2"; } > "$ENV_FILE.tmp" && mv "$ENV_FILE.tmp" "$ENV_FILE"
}
ask() { local a=""; read -r -p "$1" a || true; printf '%s' "$a"; }

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker isn't installed (or not in PATH). Install Docker Desktop first: https://docs.docker.com/get-docker/"; exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "Docker is installed but not running. Start Docker Desktop (or the docker service) and run this again."; exit 1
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
  last="$(get LUMI_CHOICE)"; last="${last:-1}"
  echo
  echo "  Lumi - how should I think this time?"
  echo
  echo "   1) Remote GPU         Kaggle / Colab / cloud link. Nothing heavy downloaded here."
  echo "   2) Ollama qwen2.5:3b   runs on this computer (about 3 GB the first time)"
  echo "   3) Ollama gemma3:1b    smallest and lightest (about 2 GB the first time)"
  echo
  pick="$(ask "  Press 1, 2 or 3 and Enter [$last]: ")"
  case "${pick:-$last}" in
    1) choice=remote ;; 2) choice=3b ;; 3) choice=1b ;;
    *) echo "  I didn't understand '$pick'."; exit 1 ;;
  esac
fi

case "$choice" in
  remote)      mode=remote; model="$(get LUMI_MODEL)"; model="${model:-qwen2.5:3b}"; num=1 ;;
  3b|2)        mode=local;  model="qwen2.5:3b"; num=2 ;;
  1b|3)        mode=local;  model="gemma3:1b";  num=3 ;;
  ollama:*)    mode=local;  model="${choice#ollama:}"; num=2 ;;
  *) echo "Unknown option '$choice'. Use: remote | 3b | 1b | ollama:NAME"; exit 1 ;;
esac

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
put LUMI_CHOICE "$num"

echo
if [ "$mode" = remote ]; then
  # switching away from a local run: stop the heavy container if it is still around
  docker compose --profile ollama stop ollama >/dev/null 2>&1 || true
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
