#!/bin/sh
# Build one release for ha-deploy's release mode (deploy/app.toml names this as `build`).
#
# ha-deploy runs it as the unprivileged deploy-build user, in a read-only export of the commit,
# with only PATH, HOME, HADEPLOY_OUT, and HADEPLOY_SHA set. Everything the app needs to run goes
# into $HADEPLOY_OUT, which ha-deploy then installs as /opt/cookbooks/releases/<sha> and stamps
# with COMMIT (what /healthz reports). This script must not write COMMIT itself.
#
# There is no venv: the service runs Alpine's gunicorn and py3-* packages (apk_packages in
# deploy/app.toml), so a release is the app's own files and nothing else. Which files is
# deploy/release-files, the list installer/build.sh ships too.
set -eu
: "${HADEPLOY_OUT:?run by ha-deploy, or set HADEPLOY_OUT to an empty directory}"
cd "$(dirname "$0")/.."
while IFS= read -r f; do
  case "$f" in '' | '#'*) continue ;; esac
  cp -R "$f" "$HADEPLOY_OUT/"
done < deploy/release-files
find "$HADEPLOY_OUT" \( -name __pycache__ -o -name .pytest_cache \) -prune -exec rm -rf {} +
