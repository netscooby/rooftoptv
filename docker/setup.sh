#!/bin/sh
set -eu
cd -- "$(dirname -- "$0")"
command -v python3 >/dev/null 2>&1 || { echo 'Install Python 3.9+ before running setup.' >&2; exit 1; }
exec python3 setup.py "$@"
