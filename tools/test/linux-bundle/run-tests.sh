#!/usr/bin/env bash
set -euo pipefail

bundle=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
if [ "$(id -u)" -eq 0 ]; then
  echo "Run this test bundle as an ordinary user, without sudo." >&2
  exit 2
fi
command -v python3 >/dev/null || { echo "Python 3.9+ is required." >&2; exit 2; }
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 2)'
scratch_parent=$(cd -- "${TMPDIR:-/tmp}" && pwd -P)
scratch=$(mktemp -d "$scratch_parent/rooftoptv-regression.XXXXXXXX")
cleanup() {
  case "$scratch" in
    "$scratch_parent"/rooftoptv-regression.*) rm -rf -- "$scratch" ;;
    *) echo "Refusing unexpected cleanup path: $scratch" >&2; return 2 ;;
  esac
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir "$scratch/work" "$scratch/tmp"
cp -R "$bundle/payload/." "$scratch/work/"
unset PYTHONPATH PYTHONHOME BASH_ENV ENV NODE_OPTIONS REC_DIR REC_MOUNT ROOFTOPTV_CONFIG ROOFTOPTV_RUNTIME
export PYTHONDONTWRITEBYTECODE=1
export TMPDIR="$scratch/tmp" TEMP="$scratch/tmp" TMP="$scratch/tmp"
export TEST_BASH="$BASH"

status=0
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/docker_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/admin_auth_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/hdhr_web_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/antenna_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/storage_rules_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/identity_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/lifecycle_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/storage_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/preflight_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/guide_fallback_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/shared_dvr_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/preferred_channels_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/quality_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/nextgen_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/caption_services_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/nextgen_caption_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/issues_retention_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/commercial_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/commercial_boundary_test.py || status=1
python3 -B "$bundle/guarded-test.py" "$scratch" tools/test/commercial_moderate_test.py || status=1
if [ "$status" -ne 0 ]; then
  echo "Regression tests failed. Temporary artifacts will now be removed." >&2
  exit "$status"
fi
echo "All regression suites passed. Temporary artifacts will now be removed."
