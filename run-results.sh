#!/bin/bash
# usaid-results — USAID Dollars to Results, rebuilt: Flask + waitress on 127.0.0.1:$PORT (through extdrive-gate).
cd /opt/services/usaid-results/app || exit 1
export PATH="/opt/homebrew/bin:/usr/bin:/bin" DTR_DATA="/Volumes/8tb-ext/data/usaid-results"
exec /opt/services/usaid-archives/venv/bin/waitress-serve --host=127.0.0.1 --port="${PORT:-8403}" --threads=8 results_app:app
