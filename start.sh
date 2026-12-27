#!/usr/bin/env bash
set -u
# Boot fast; refresh the extractor in the background for the next restart.
( timeout 240 pip install --quiet --disable-pip-version-check --upgrade yt-dlp >/dev/null 2>&1 & )
exec python -u main.py
