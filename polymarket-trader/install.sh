#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -m venv .venv
.venv/bin/pip install -U pip
.venv/bin/pip install -r requirements.txt
[ -f .env ] || cp .env.example .env
[ -f config.json ] || cp config.example.json config.json
echo "Installed. Paper (no keys needed): ./run.sh"
echo "Dry-run one scan:                 ./run.sh --dry"
