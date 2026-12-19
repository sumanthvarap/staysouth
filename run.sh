#!/usr/bin/env bash
# One-command start for macOS and Linux.
set -e
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
source .venv/bin/activate
pip install -q -r requirements.txt

if [ ! -f "instance/stays.db" ]; then
  python seed.py
fi

python app.py
