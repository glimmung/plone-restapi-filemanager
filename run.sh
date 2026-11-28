#!/usr/bin/env bash
# Run the plone-fm local file browser.
#
# Usage: ./run.sh [extra py4web run arguments...]
#
# Set PLONE_FM_INSECURE=1 to skip TLS certificate verification when talking
# to a Plone site with a self-signed certificate.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x ".venv/bin/py4web" ]; then
  echo "error: virtualenv not found; run:  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi

exec .venv/bin/py4web run apps \
  --root_app plone_fm \
  --app_names plone_fm \
  --dashboard_mode none \
  -Y \
  "$@"
