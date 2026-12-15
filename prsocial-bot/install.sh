#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt
python3 -m pip install -e . || true
if [ ! -f config.json ]; then
  cp config.example.json config.json
  echo "created config.json - fill it in, then run: ./run.sh doctor"
fi
