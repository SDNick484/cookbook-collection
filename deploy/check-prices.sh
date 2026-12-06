#!/bin/sh
# Nightly eBay price check for wanted cookbooks (README, "Watching eBay prices").
#
# deploy/app.toml declares it as a [[cron]] job: ha-deploy installs a wrapper as
# /etc/periodic/daily/cookbooks-check-prices that runs this file from /opt/cookbooks/current as
# the cookbooks user, with an empty environment. On a server without ha-deploy the installer
# writes a wrapper of the same name that does the same from /opt/cookbooks.
#
# It reads the settings itself (/etc/conf.d/cookbooks is mode 640, group cookbooks), does nothing
# when either eBay setting is empty, and appends the run's lines (counts only, never a setting's
# value) to the service's log. HA_PRICE_WEBHOOK_URL, when set there, comes along (set -a exports it) so a deal is
# announced from this run, waited for. Exits 0 whenever the database exists, so eBay being down or the
# key being refused never makes the nightly job fail.
#
# The overrides are for tests: CONF, APP_DIR, LOG and PYTHON.
set -u
CONF=${CONF:-/etc/conf.d/cookbooks}
LOG=${LOG:-/var/log/cookbooks.log}
PYTHON=${PYTHON:-python3}
if [ -z "${APP_DIR:-}" ]; then
	if [ -e /opt/cookbooks/current ]; then APP_DIR=/opt/cookbooks/current; else APP_DIR=/opt/cookbooks; fi
fi
EBAY_CLIENT_ID=
EBAY_CLIENT_SECRET=
if [ -r "$CONF" ]; then
	set -a
	# shellcheck disable=SC1090  # the owner's config file, at a path chosen at run time
	. "$CONF"
	set +a
fi
if [ -z "$EBAY_CLIENT_ID" ] || [ -z "$EBAY_CLIENT_SECRET" ]; then
	exit 0
fi
: "${DATA_DIR:=/var/lib/cookbooks}"
export DATA_DIR EBAY_CLIENT_ID EBAY_CLIENT_SECRET
# TZ is exported only when set: an empty TZ would mean UTC and override /etc/localtime
if [ -n "${TZ:-}" ]; then export TZ; else unset TZ; fi
cd "$APP_DIR" || exit 1
exec "$PYTHON" -m prices --nightly >>"$LOG" 2>&1
