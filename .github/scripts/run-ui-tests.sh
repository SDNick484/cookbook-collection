#!/bin/sh
# CI: run the browser tests and fail if any of them skips.
#
#   sh .github/scripts/run-ui-tests.sh            # PYTHON=python3 to pick the interpreter (default: python)
#
# These files call pytest.importorskip("playwright.sync_api") and skip a test when Chromium can't launch. On a
# machine with a broken browser install that leaves a green run that tested nothing, so here every file is run on its
# own and must report passes and no skips. Needs Playwright and Chromium (see requirements-ui.txt).
set -eu
cd "$(dirname "$0")/../.."
PYTHON=${PYTHON:-python}
out=$(mktemp)
trap 'rm -f "$out"' EXIT

failed=0
for f in \
    tests/test_ask_ui.py \
    tests/test_ask_gate.py \
    tests/test_frontend_errors.py \
    tests/test_uid_route.py \
    tests/test_csp_browser.py \
    tests/test_tap_targets.py \
    tests/test_wanted_ui.py \
    tests/test_checklist_ui.py \
    tests/test_details_ui.py \
    tests/test_capture_ui.py \
    tests/test_digital_ui.py \
    tests/test_favorites_ui.py \
    tests/test_remembered_ui.py \
    tests/test_theme_ui.py \
    tests/test_offline_ui.py \
    tests/test_photos_ui.py \
    tests/test_editor_layout_ui.py tests/test_cook_ui.py tests/test_catalog_ui.py \
; do
    printf '\n== %s\n' "$f"
    status=0
    "$PYTHON" -m pytest -q -rs -p no:cacheprovider "$f" > "$out" 2>&1 || status=$?
    cat "$out"
    if [ "$status" -ne 0 ]; then
        echo "FAIL: $f: pytest exited $status" >&2
        failed=1
    elif grep -Eq '^SKIPPED |[0-9]+ skipped' "$out"; then
        echo "FAIL: $f: a test was skipped (is Chromium installed?)" >&2
        failed=1
    elif ! grep -Eq '[0-9]+ passed' "$out"; then
        echo "FAIL: $f: no test passed" >&2
        failed=1
    fi
done
exit "$failed"
