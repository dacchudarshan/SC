#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

WOKWI_PORT="$(python3 -c 'import tomllib; from pathlib import Path; print(tomllib.loads(Path("iot/wokwi/wokwi.toml").read_text())["wokwi"]["rfc2217ServerPort"])')"
wait_seconds="${SCDLS_WOKWI_SHUTDOWN_TIMEOUT:-30}"
[[ "$wait_seconds" =~ ^[0-9]+$ ]] || {
  printf '%s\n' 'SCDLS_WOKWI_SHUTDOWN_TIMEOUT must be a whole number of seconds.' >&2
  exit 1
}

port_listener() {
  lsof -nP -t -iTCP:"$WOKWI_PORT" -sTCP:LISTEN 2>/dev/null | head -n 1 || true
}

if [[ -n "$(port_listener)" ]]; then
  printf '%s\n' 'Stop the local simulator in VS Code: Cmd+Shift+P → Stop Simulation'
  printf 'Waiting up to %s seconds for RFC2217 port %s to close before stopping Docker services...\n' \
    "$wait_seconds" "$WOKWI_PORT"
  for ((attempt = 1; attempt <= wait_seconds; attempt++)); do
    [[ -z "$(port_listener)" ]] && break
    sleep 1
  done
  [[ -z "$(port_listener)" ]] || {
    printf 'Port %s is still listening; Docker services were left running.\n' "$WOKWI_PORT" >&2
    exit 1
  }
fi

docker compose --profile development stop locker-simulator frontend backend mysql
printf '%s\n' 'Stopped the local simulator, frontend, Django, and MySQL containers. The MySQL volume was preserved.'
