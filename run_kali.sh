#!/usr/bin/env bash
set -euo pipefail
# BountyPilot 12.0.2

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
mkdir -p data
[ -f .env ] || cp .env.example .env

VENV_CREATED=0
if [ -x "$ROOT/venv/bin/python" ]; then
  PYTHON="$ROOT/venv/bin/python"
elif [ -x "$ROOT/.venv/bin/python" ]; then
  PYTHON="$ROOT/.venv/bin/python"
else
  python3 -m venv "$ROOT/venv"
  PYTHON="$ROOT/venv/bin/python"
  VENV_CREATED=1
fi

# Read only the numeric PORT setting from .env. Do not source .env as shell
# code; it contains application configuration and may include secrets.
ENV_PORT="$("$PYTHON" -c 'from pathlib import Path
for line in Path(".env").read_text(encoding="utf-8").splitlines():
    line=line.strip()
    if line and not line.startswith("#") and "=" in line and line.split("=",1)[0].strip()=="PORT":
        print(line.split("=",1)[1].split("#",1)[0].strip().strip("\"\x27")); break' 2>/dev/null || true)"
PORT="${PORT:-${ENV_PORT:-8787}}"
if ! [[ "$PORT" =~ ^[0-9]{1,5}$ ]] || (( 10#$PORT < 1 || 10#$PORT > 65535 )); then
  echo "Invalid PORT; use a number from 1 to 65535." >&2
  exit 2
fi
PORT="$((10#$PORT))"
URL="http://127.0.0.1:${PORT}"
EXPECTED_VERSION="$("$PYTHON" -c 'import app; print(app.__version__)')"
if [ -z "$EXPECTED_VERSION" ]; then
  echo "Could not read the packaged BountyPilot version from app.__version__." >&2
  exit 1
fi

is_expected_health() {
  printf '%s' "$1" | "$PYTHON" -c 'import json,sys
try: data=json.load(sys.stdin)
except Exception: sys.exit(1)
sys.exit(0 if data.get("ok") is True and data.get("product")=="BountyPilot" and str(data.get("version"))==sys.argv[1] else 1)' "$EXPECTED_VERSION"
}

if HEALTH="$(curl --fail --silent --show-error --connect-timeout 1 --max-time 3 "$URL/health" 2>/dev/null)"; then
  if is_expected_health "$HEALTH"; then
    echo "BountyPilot ${EXPECTED_VERSION} is already running at ${URL}."
    command -v xdg-open >/dev/null 2>&1 && xdg-open "$URL" >/dev/null 2>&1 || true
    exit 0
  fi
  echo "A service with a different product or version is already responding on port ${PORT}. Stop it before launching this build." >&2
  exit 1
fi

if "$PYTHON" -c 'import socket,sys
s=socket.socket(); s.settimeout(0.5)
try: s.connect(("127.0.0.1",int(sys.argv[1])))
except OSError: sys.exit(1)
else: sys.exit(0)
finally: s.close()' "$PORT"; then
  echo "Port ${PORT} is already occupied, but its health/version could not be verified. Stop that process before launching BountyPilot." >&2
  exit 1
fi

PYTHON_VERSION="$("$PYTHON" -c 'import sys; print(".".join(map(str,sys.version_info[:3])))')"
REQ_HASH="$(sha256sum requirements.txt | awk '{print $1}')"
DEPS_FINGERPRINT="$(printf '%s|%s' "$REQ_HASH" "$PYTHON_VERSION" | sha256sum | awk '{print $1}')"
if [ "$VENV_CREATED" -eq 1 ] || [ ! -f data/.requirements.sha256 ] || [ "$(cat data/.requirements.sha256)" != "$DEPS_FINGERPRINT" ]; then
  if ! "$PYTHON" -m pip install -r requirements.txt >data/bountypilot-install.log 2>&1; then
    cat data/bountypilot-install.log >&2
    exit 1
  fi
  printf '%s' "$DEPS_FINGERPRINT" >data/.requirements.sha256
fi

PID=""
cleanup() {
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    kill -TERM "$PID" 2>/dev/null || true
    for _ in {1..20}; do
      kill -0 "$PID" 2>/dev/null || break
      sleep 0.1
    done
    kill -KILL "$PID" 2>/dev/null || true
    wait "$PID" 2>/dev/null || true
  fi
  if [ -n "$PID" ]; then rm -f data/bountypilot.pid; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

"$PYTHON" -m app >data/bountypilot.log 2>&1 &
PID=$!
printf '%s\n' "$PID" >data/bountypilot.pid

READY=0
for _ in {1..120}; do
  if HEALTH="$(curl --fail --silent --connect-timeout 1 --max-time 2 "$URL/health" 2>/dev/null)" && is_expected_health "$HEALTH"; then
    READY=1
    break
  fi
  if ! kill -0 "$PID" 2>/dev/null; then
    cat data/bountypilot.log >&2
    exit 1
  fi
  sleep 0.25
done

if [ "$READY" -ne 1 ]; then
  echo "BountyPilot did not report the expected version ${EXPECTED_VERSION} at ${URL} before the readiness timeout." >&2
  cat data/bountypilot.log >&2
  exit 1
fi

command -v xdg-open >/dev/null 2>&1 && xdg-open "$URL" >/dev/null 2>&1 || true
echo "BountyPilot ${EXPECTED_VERSION} is ready at ${URL} (PID ${PID}). Press Ctrl+C to stop it."
wait "$PID"
