#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

fail() {
  printf 'SCDLS development startup failed: %s\n' "$1" >&2
  exit 1
}

wait_for_url() {
  local name="$1"
  local url="$2"
  local attempt
  for ((attempt = 1; attempt <= 90; attempt++)); do
    if curl --silent --show-error --fail --max-time 3 "$url" >/dev/null 2>&1; then
      printf '%s is ready: %s\n' "$name" "$url"
      return
    fi
    sleep 1
  done
  docker compose ps
  fail "$name did not become ready within 90 seconds."
}

printf '%s\n' 'Starting local MySQL, Django, and independent sensor simulator services...'
docker compose --profile development up -d mysql backend locker-simulator

for ((attempt = 1; attempt <= 90; attempt++)); do
  mysql_container_id="$(docker compose ps -q mysql)"
  if [[ -n "$mysql_container_id" ]] \
    && [[ "$(docker inspect --format '{{.State.Health.Status}}' "$mysql_container_id" 2>/dev/null || true)" == "healthy" ]]; then
    printf '%s\n' 'MySQL is healthy.'
    break
  fi
  if ((attempt == 90)); then
    docker compose ps
    fail 'MySQL did not become healthy within 90 seconds.'
  fi
  sleep 1
done

wait_for_url 'Django' 'http://127.0.0.1:8000/api/health/'
curl --silent --show-error --fail --max-time 5 http://127.0.0.1:8000/ >/dev/null \
  || fail 'Django did not serve the template frontend.'
printf '%s\n' 'Django template frontend is ready at http://127.0.0.1:8000/'

WOKWI_PORT="$(python3 -c 'import tomllib; from pathlib import Path; print(tomllib.loads(Path("iot/wokwi/wokwi.toml").read_text())["wokwi"]["rfc2217ServerPort"])')"
port_listener() {
  lsof -nP -t -iTCP:"$WOKWI_PORT" -sTCP:LISTEN 2>/dev/null | head -n 1 || true
}

listener="$(port_listener)"
if [[ -n "$listener" ]]; then
  printf 'RFC2217 port %s is listening. This is separate from the five-locker software simulator.\n' "$WOKWI_PORT"
else
  printf 'RFC2217 port %s is not listening; the Wokwi extension requires its VS Code Start Simulator action.\n' "$WOKWI_PORT"
fi

wait_seconds="${SCDLS_SIMULATION_STARTUP_TIMEOUT:-120}"
[[ "$wait_seconds" =~ ^[0-9]+$ ]] || fail 'SCDLS_SIMULATION_STARTUP_TIMEOUT must be a whole number of seconds.'
printf 'Waiting up to %s seconds for fresh authenticated readings from all five locker channels...\n' "$wait_seconds"
for ((attempt = 1; attempt <= wait_seconds; attempt++)); do
  simulator_id="$(docker compose --profile development ps -q locker-simulator)"
  [[ -n "$simulator_id" ]] || fail 'The locker-simulator container was not created.'
  simulator_state="$(docker inspect --format '{{.State.Status}}' "$simulator_id" 2>/dev/null || true)"
  [[ "$simulator_state" == "running" ]] || {
    docker compose --profile development ps locker-simulator
    fail 'The independent sensor simulator exited before publishing telemetry.'
  }
  if ! coverage="$(docker compose exec -T backend python manage.py shell -c '
from datetime import timedelta
from django.utils import timezone
from lockers.models import LockerSensorReading
expected = {"{:03d}".format(number) for number in range(1, 6)}
fresh = set(LockerSensorReading.objects.filter(
    source__in=("PHYSICAL", "WOKWI_SIMULATED", "SOFTWARE_SIMULATED"),
    received_at__gte=timezone.now() - timedelta(seconds=30),
).values_list("locker__code", flat=True))
print(len(expected & fresh))
print(",".join(sorted(expected - fresh)))
' 2>/dev/null | tail -n 2)"; then
    fail 'Could not query fresh sensor-reading coverage from Django.'
  fi
  fresh_count="$(printf '%s\n' "$coverage" | head -n 1)"
  missing_codes="$(printf '%s\n' "$coverage" | tail -n 1)"
  if [[ "$fresh_count" == "5" && -z "$missing_codes" ]]; then
    printf '%s\n' 'PASS: fresh authenticated readings are persisted for lockers 001 through 005.'
    printf '%s\n' 'Software readings are labeled SOFTWARE_SIMULATED; Wokwi and physical sources remain distinct.'
    exit 0
  fi
  sleep 1
done

fail 'Fresh readings did not arrive for all five lockers before the startup timeout.'
