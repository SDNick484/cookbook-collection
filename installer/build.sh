#!/bin/sh
# Build the one-file installer: dist/setup-cookbooks.sh (shell header + base64 tarball of the app).
# The Home Assistant webhook ID for health alerts isn't kept in the repo; pass it in if you want it baked in:
#   HA_WEBHOOK_ID=<your-webhook-id> sh installer/build.sh
set -eu
cd "$(dirname "$0")/.."
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
mkdir -p dist "$STAGE/cookbooks"
# What the service runs is deploy/release-files, the same list deploy/build.sh ships as a release.
while IFS= read -r f; do
  case "$f" in '' | '#'*) continue ;; esac
  cp -r "$f" "$STAGE/cookbooks/"
done < deploy/release-files
cp -r README.md tests "$STAGE/cookbooks/"
mkdir "$STAGE/cookbooks/deploy"
cp deploy/cookbooks.initd "$STAGE/cookbooks/deploy/"   # the installer installs it as /etc/init.d/cookbooks
cp -p deploy/check-prices.sh "$STAGE/cookbooks/deploy/"  # the nightly price check (deploy/app.toml's [[cron]])
find "$STAGE" \( -name __pycache__ -o -name .pytest_cache \) -prune -exec rm -rf {} +
# COMMIT is what /healthz reports as "commit": the SHA, then owner/name, the same two lines
# ha-deploy writes into a release. Only a clean git checkout of this repo gets one: a build
# with local changes is not that commit.
if [ -e .git ] && SHA=$(git rev-parse --verify -q 'HEAD^{commit}' 2>/dev/null) &&
   [ -z "$(git status --porcelain 2>/dev/null)" ]; then
  printf '%s\n%s\n' "$SHA" "${COOKBOOKS_REPO:-SDNick484/cookbook-collection}" > "$STAGE/cookbooks/COMMIT"
else
  echo "Not a clean git checkout: the payload has no COMMIT, so /healthz will report \"commit\": null."
fi
OUT=dist/setup-cookbooks.sh
ESC_HOOK=$(printf '%s' "${HA_WEBHOOK_ID:-}" | sed 's/[\\&|]/\\&/g')
# Don't leak the builder's user/group into the archive. GNU tar can rewrite it; BusyBox tar (Alpine's
# default) can't, so chown the staged copy when we're root. The installer chowns to root on install anyway.
if tar --version 2>/dev/null | grep -q 'GNU tar'; then
  set -- --owner=0 --group=0 --numeric-owner
else
  set --
  if [ "$(id -u)" = 0 ]; then chown -R 0:0 "$STAGE/cookbooks"; fi
fi
# Build the tarball as its own step: inside a pipeline, `set -e` only sees base64's exit status.
tar "$@" -C "$STAGE" -czf "$STAGE/payload.tgz" cookbooks
{
  sed "s|__HA_WEBHOOK_ID__|$ESC_HOOK|" installer/setup-head.sh
  echo "__PAYLOAD_BELOW__"
  base64 < "$STAGE/payload.tgz"
} > "$OUT"
chmod +x "$OUT"
sh -n "$OUT"
# Round-trip the payload the same way setup-head.sh extracts it.
sed -n '/^__PAYLOAD_BELOW__$/,$p' "$OUT" | tail -n +2 | base64 -d | tar tzf - >/dev/null
echo "Built $OUT"
