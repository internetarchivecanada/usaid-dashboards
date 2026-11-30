#!/bin/bash
# usaid-roadmaps — USAID Country Roadmaps, rebuilt: Flask + waitress on 127.0.0.1:$PORT, launchd KeepAlive (through extdrive-gate).
cd /opt/services/usaid-roadmaps/app || exit 1
export PATH="/opt/homebrew/bin:/usr/bin:/bin" RM_DATA="/Volumes/8tb-ext/data/usaid-roadmaps"
exec /opt/services/usaid-archives/venv/bin/waitress-serve --host=127.0.0.1 --port="${PORT:-8402}" --threads=8 roadmaps_app:app
