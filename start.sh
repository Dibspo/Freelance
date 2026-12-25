#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

if [[ ! -f .env ]]; then
    cp .env.example .env
    printf '%s\n' "Created .env from .env.example. Add Telegram settings to enable the bot."
fi

if command -v uv >/dev/null 2>&1; then
    uv sync --locked --python 3.12
    exec uv run --locked python -m app.main
fi

PYTHON312=""
for candidate in python3.12 python3; do
    if command -v "$candidate" >/dev/null 2>&1 &&
       "$candidate" -c 'import sys; raise SystemExit(sys.version_info[:2] != (3, 12))'; then
        PYTHON312="$candidate"
        break
    fi
done

if [[ -z "$PYTHON312" ]]; then
    printf '%s\n' "Python 3.12 or uv is required. Install one and run start.sh again." >&2
    exit 1
fi

VENV=".venv312"
if [[ ! -x "$VENV/bin/python" ]]; then
    "$PYTHON312" -m venv "$VENV"
fi

"$VENV/bin/python" -m pip install --disable-pip-version-check -r requirements.txt
exec "$VENV/bin/python" -m app.main
