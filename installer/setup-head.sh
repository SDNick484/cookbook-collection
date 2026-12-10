#!/bin/sh
# Cookbook Collection installer for Alpine Linux (OpenRC). Build with installer/build.sh.
# Re-runnable: upgrades the app in place; never touches existing data, and only *adds*
# missing settings to existing config files.
#
# On a host where ha-deploy's release mode deploys the app (/opt/cookbooks/current exists) it leaves
# the app, the init script, and the running service alone, and only adds missing settings, the log
# rotation config (when absent), and the backup, restore, and health jobs.
#
#   sh setup-cookbooks.sh               install / upgrade
#   sh setup-cookbooks.sh --uninstall   remove app + service (keeps /var/lib/cookbooks and backups)
set -eu

APP_DIR=/opt/cookbooks
DATA_DIR=/var/lib/cookbooks
CONF=/etc/conf.d/cookbooks
OPS_CONF=/etc/conf.d/app-ops
PORT=8767
SVC_USER=cookbooks
HA_WEBHOOK_ID=${HA_WEBHOOK_ID:-__HA_WEBHOOK_ID__}  # filled in by build.sh, or set when running

if [ "$(id -u)" != 0 ]; then echo "Run as root"; exit 1; fi

if [ "${1:-}" = "--uninstall" ]; then
  rc-service cookbooks stop 2>/dev/null || true
  rc-update del cookbooks default 2>/dev/null || true
  rm -f /etc/init.d/cookbooks /etc/periodic/daily/app-backup /etc/periodic/15min/app-health /usr/local/bin/app-restore
  rm -rf "$APP_DIR"
  echo "Removed app, service and scheduled jobs. Data kept in $DATA_DIR, backups in /var/backups/apps."
  exit 0
fi

# Under ha-deploy's release mode (deploy/app.toml) the code is /opt/cookbooks/releases/<sha>, with
# /opt/cookbooks/current pointing at the running one. This installer then leaves /opt/cookbooks, the
# init script, and the running service alone: upgrades come from merges to main, and ha-deploy takes
# its own snapshot of the data before each one.
RELEASE=0
if [ -e "$APP_DIR/current" ] || [ -L "$APP_DIR/current" ]; then RELEASE=1; fi

echo "==> Installing packages"
apk add --no-cache python3 py3-flask py3-gunicorn py3-pillow py3-jwt py3-cryptography poppler-utils sqlite tzdata logrotate >/dev/null

if ! python3 -c "import sqlite3; c=sqlite3.connect(':memory:'); c.execute('create virtual table t using fts5(x)')" 2>/dev/null; then
  echo "    note: this sqlite has no FTS5; search will fall back to simple matching"
fi

# an upgrade can clean up data when it first starts, so keep a copy of the database as it was
# (not under release mode: this run does not change the app)
if [ "$RELEASE" = 0 ] && [ -f "$DATA_DIR/cookbooks.db" ]; then
  PRE=/var/backups/apps/cookbooks-before-upgrade-$(date +%Y%m%d-%H%M%S).db
  mkdir -p /var/backups/apps
  if sqlite3 -cmd ".timeout 30000" "$DATA_DIR/cookbooks.db" ".backup '$PRE'" && gzip "$PRE"; then
    echo "==> Saved the database as it was before this upgrade: $PRE.gz"
  else
    rm -f "$PRE"
    echo "    couldn't save a pre-upgrade copy of the database; stopping so nothing changes"; exit 1
  fi
fi

# stop with the *old* init script before replacing it (v1 used start-stop-daemon, v2 supervise-daemon)
if [ "$RELEASE" = 0 ] && [ -x /etc/init.d/cookbooks ]; then rc-service cookbooks stop >/dev/null 2>&1 || true; fi

echo "==> Creating user and folders"
addgroup -S "$SVC_USER" 2>/dev/null || true
id "$SVC_USER" >/dev/null 2>&1 || adduser -S -D -H -h "$DATA_DIR" -s /sbin/nologin -G "$SVC_USER" "$SVC_USER"
addgroup "$SVC_USER" "$SVC_USER" 2>/dev/null || true
mkdir -p "$APP_DIR" "$DATA_DIR/covers" "$DATA_DIR/photos" /var/lib/app-ops /var/backups/apps
# Cooking history now comes from Dinner Log over HTTP (DINNERLOG_API_URL); older versions read its
# database file through this group, so take that access away.
delgroup "$SVC_USER" dinnerlog 2>/dev/null || true

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
sed -n '/^__PAYLOAD_BELOW__$/,$p' "$0" | tail -n +2 | base64 -d | tar xz -C "$TMP"
if [ "$RELEASE" = 1 ]; then
  echo "==> $APP_DIR/current exists: the app is deployed by ha-deploy, so $APP_DIR is left as it is"
  PAYLOAD="$TMP/cookbooks"   # only the ops scripts are installed from it
else
  echo "==> Unpacking app"
  rm -rf "$APP_DIR.new" && mv "$TMP/cookbooks" "$APP_DIR.new"
  rm -rf "$APP_DIR.old"; [ -d "$APP_DIR" ] && mv "$APP_DIR" "$APP_DIR.old"
  mv "$APP_DIR.new" "$APP_DIR"; rm -rf "$APP_DIR.old"
  chown -R root:root "$APP_DIR"
  chmod 755 "$APP_DIR"   # whatever the builder's umask was; ha-deploy also refuses a looser or foreign one
  PAYLOAD="$APP_DIR"
fi
chown -R "$SVC_USER" "$DATA_DIR"

# older versions named the ops files after the container; move them to the generic names
sh "$PAYLOAD/ops/migrate-ops"

# ---------------------------------------------------------------- config
add_setting() {  # add_setting FILE KEY VALUE COMMENT — only if KEY isn't there yet
  grep -q "^$2=" "$1" 2>/dev/null && return 0
  printf '\n# %s\n%s="%s"\n' "$4" "$2" "$3" >> "$1"
  ADDED="${ADDED:-} $2"
}
UPGRADE=0; [ -f "$CONF" ] && UPGRADE=1  # an existing config means an upgrade
if [ ! -f "$CONF" ]; then
  echo "==> Writing $CONF"
  cat > "$CONF" <<EOF
# Cookbook Collection configuration — after editing: rc-service cookbooks restart
PORT=$PORT
DATA_DIR=$DATA_DIR
EOF
fi
add_setting "$CONF" CF_TEAM_DOMAIN "" "Cloudflare Access team domain, e.g. yourteam.cloudflareaccess.com"
add_setting "$CONF" CF_AUD "" "AUD tag of the Cookbooks Access application (path: admin)"
add_setting "$CONF" ADMIN_EMAILS "" "Only these emails may edit (comma separated); empty = anyone the Access policy lets in"
add_setting "$CONF" LAN_EDIT 0 "1 = direct LAN requests (not through Cloudflare) may edit; see LAN_CIDRS and LAN_HOSTS"
add_setting "$CONF" LAN_CIDRS "" "Networks LAN editing is allowed from, comma separated; empty = loopback + private ranges"
add_setting "$CONF" LAN_HOSTS "" "Names (besides IP addresses and localhost) accepted in the URL for LAN editing, e.g. cookbooks.lan"
add_setting "$CONF" ALLOWED_ORIGINS "" "Extra origins allowed to send edits, e.g. https://cookbooks.example.com (rarely needed)"
add_setting "$CONF" BIND 0.0.0.0 "Address the app listens on; 127.0.0.1 when cloudflared runs on this server and LAN_EDIT=0"
add_setting "$CONF" DINNERLOG_API_URL "" "Dinner Log's private address, e.g. http://127.0.0.1:8000 — reads cooking history"
add_setting "$CONF" DINNERLOG_TOKEN "" "Dinner Log's HISTORY_TOKEN (set the same value there)"
add_setting "$CONF" ANTHROPIC_API_KEY "" "Claude API key for reading photos of index pages (console.anthropic.com)"
add_setting "$CONF" ANTHROPIC_MODEL claude-sonnet-5-5 "Model used for photo import"
add_setting "$CONF" ANTHROPIC_EFFORT low "Claude effort for index photos (low, medium, high, or empty)"
add_setting "$CONF" PHOTO_DAILY_LIMIT 100 "Most index pages read from photos per day, all editors together"
add_setting "$CONF" ANTHROPIC_SEARCH_KEY "" "Claude API key for AI search (Ask); empty = use ANTHROPIC_API_KEY; Ask is off if both are empty"
add_setting "$CONF" ANTHROPIC_SEARCH_MODEL claude-haiku-5-5 "Model used for AI search (Ask)"
add_setting "$CONF" ASK_DAILY_LIMIT 200 "Most Ask questions per day, all editors together"
add_setting "$CONF" MCP_TOKEN "$(head -c 24 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=')" \
  "Secret for private MCP tools: send Authorization: Bearer <MCP_TOKEN> to /mcp. Several, comma separated, while rotating"
add_setting "$CONF" MCP_PUBLIC 1 "1 = /mcp without a token serves public search (books, recipes, pages)"
add_setting "$CONF" MCP_WRITE 0 "1 = the MCP write tools (set_want_to_try, update_book), only for a token sent as a Bearer header"
add_setting "$CONF" MCP_URL_TOKEN 1 "1 = also accept the token in the URL, /mcp/<MCP_TOKEN> (always read-only); 0 = header only"
add_setting "$CONF" PUBLIC_INDEXING 1 "1 = search engines may index the public catalog; 0 = robots.txt disallows everything and pages say noindex (/admin and /mcp are disallowed either way)"
add_setting "$CONF" WISHLIST_URL http://127.0.0.1:8766 "Family wish list app (local) for 'Add to a wish list'"
add_setting "$CONF" WISHLIST_BOOK_URL "https://www.amazon.com/s?k={q}" "Shopping link put on wish list items; {q} = ISBN (or title + author)"
add_setting "$CONF" WISHLIST_PUBLIC_URL "" "Browser link to the wish list app, shown after Bought it, e.g. https://wishlist.example.com"
add_setting "$CONF" DINNERLOG_URL "" "Dinner Log's public address, e.g. https://dinners.example.com — turns on 'Log this dinner' links"
add_setting "$CONF" TZ "" "Time zone, e.g. America/Los_Angeles: daily limits (Ask, photo import) reset at local midnight in it; empty = this server's own zone (UTC unless /etc/localtime is set)"
add_setting "$CONF" HOUSE_BOOK_TITLE "House Recipes" "Title of the house book (your own recipes) when it is first created; rename it in the editor later"
add_setting "$CONF" RETURN_URL_ORIGINS "" "Origins the recipe editor may send you back to after a save, e.g. https://dinners.example.com (comma separated)"
add_setting "$CONF" CHANGES_KEEP_DAYS 180 "Days of change history (More -> Recent changes) to keep for undo; pruned at startup; 0 = keep everything"
add_setting "$CONF" EBAY_CLIENT_ID "" "eBay production App ID (developer.ebay.com) for the Wanted list's price watch; empty = price watch off"
add_setting "$CONF" EBAY_CLIENT_SECRET "" "eBay production Cert ID (the client secret) that goes with EBAY_CLIENT_ID"
add_setting "$CONF" EBAY_SHIP_ZIP "" "Optional 5-digit US ZIP that eBay works out shipping costs for, e.g. 10001; never shown or logged"
add_setting "$CONF" HA_PRICE_WEBHOOK_URL "" "Optional Home Assistant webhook URL told once when a wanted book is listed at or under its target price; a secret, never shown or logged"
add_setting "$CONF" READ_TOKEN "$(head -c 24 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=')" \
  "Read-only bearer token for Dinner Log's 'Pick for tonight' (set the same value as COOKBOOK_TOKEN there)"
chmod 640 "$CONF"; chown root:"$SVC_USER" "$CONF"

[ -f "$OPS_CONF" ] || printf '# Backups + health alerts for the apps on this server (scripts in /usr/local/bin)\n' > "$OPS_CONF"
add_setting "$OPS_CONF" HA_URL "" "Home Assistant LAN address, e.g. http://192.168.1.50:8123 (alerts are off until set)"
add_setting "$OPS_CONF" HA_WEBHOOK_ID "$HA_WEBHOOK_ID" "Webhook ID of the Home Assistant automation that receives app health alerts"
add_setting "$OPS_CONF" BACKUP_TARGET "" "Optional folder on other storage (e.g. an NFS mount from a NAS) that also gets photos/covers"
add_setting "$OPS_CONF" HOST_LABEL "" "Name for this server in alerts; empty = its hostname"
add_setting "$OPS_CONF" KEEP_DAYS 14 "Days of nightly database snapshots to keep"
chmod 600 "$OPS_CONF"

# ---------------------------------------------------------------- service
# The tracked init script (deploy/cookbooks.initd). Under release mode ha-deploy installs it from
# the release, so it is not replaced here.
[ "$RELEASE" = 1 ] || install -m 755 "$APP_DIR/deploy/cookbooks.initd" /etc/init.d/cookbooks

# ---------------------------------------------------------------- log rotation
# gunicorn keeps /var/log/cookbooks.log open, so that one is rotated by copy-and-truncate: no restart, and at worst
# a line written in the instant between the copy and the truncate is lost. app-ops.log is appended to by short-lived
# scripts that reopen it each time, so it rotates normally. The file is written only when it doesn't exist: once
# it's there it belongs to the owner, and an upgrade never touches it.
echo "==> Setting up log rotation"
LOGROTATE_CONF=/etc/logrotate.d/cookbooks
mkdir -p /etc/logrotate.d
if [ -f "$LOGROTATE_CONF" ]; then
  echo "    keeping your existing $LOGROTATE_CONF"
else
  cat > "$LOGROTATE_CONF" <<'EOF'
/var/log/cookbooks.log {
    weekly
    maxsize 10M
    rotate 8
    compress
    delaycompress
    missingok
    notifempty
    copytruncate
}

/var/log/app-ops.log {
    monthly
    maxsize 5M
    rotate 6
    compress
    delaycompress
    missingok
    notifempty
    create 0644 root root
}
EOF
  chmod 644 "$LOGROTATE_CONF"  # logrotate ignores files in logrotate.d that aren't 0644/0444, whatever the umask was
fi
# the logrotate package may or may not bring its own daily job; make sure there is one
if [ ! -e /etc/periodic/daily/logrotate ]; then
  mkdir -p /etc/periodic/daily
  printf '#!/bin/sh\nexec %s /etc/logrotate.conf\n' "$(command -v logrotate)" > /etc/periodic/daily/logrotate
  chmod 755 /etc/periodic/daily/logrotate
fi
logrotate -d "$LOGROTATE_CONF" >/dev/null 2>&1 \
  || echo "    note: $LOGROTATE_CONF doesn't pass 'logrotate -d'; logs won't rotate until it does"

# ---------------------------------------------------------------- ops jobs
echo "==> Installing nightly backups and health checks"
install -m 755 "$PAYLOAD/ops/app-backup" "$PAYLOAD/ops/app-notify" "$PAYLOAD/ops/app-restore" /usr/local/bin/
mkdir -p /etc/periodic/daily /etc/periodic/15min
ln -sf /usr/local/bin/app-backup /etc/periodic/daily/app-backup
install -m 755 "$PAYLOAD/ops/app-health" /etc/periodic/15min/app-health
# The nightly eBay price check (deploy/check-prices.sh), as the cookbooks user. Under release mode
# ha-deploy writes this job from deploy/app.toml's [[cron]]; here it is written only when absent.
PRICE_JOB=/etc/periodic/daily/cookbooks-check-prices
if [ "$RELEASE" = 0 ] && [ ! -e "$PRICE_JOB" ]; then
  cat > "$PRICE_JOB" <<EOF
#!/bin/sh
# Written by the Cookbook Collection installer: the nightly eBay price check, run as $SVC_USER.
if [ -e $APP_DIR/current ]; then d=$APP_DIR/current; else d=$APP_DIR; fi
exec su -s /bin/sh $SVC_USER -c "\$d/deploy/check-prices.sh"
EOF
  chmod 755 "$PRICE_JOB"
fi
rc-update add crond default >/dev/null 2>&1 || true
rc-service crond start >/dev/null 2>&1 || true

rc-update add cookbooks default >/dev/null 2>&1 || true
if [ "$RELEASE" = 1 ]; then
  echo "==> Not restarting: the service keeps running the release ha-deploy put in $APP_DIR/current"
else
  echo "==> Starting service"
  rc-service cookbooks start
fi

i=0
until wget -qO- "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; do
  i=$((i+1)); [ $i -gt 25 ] && { echo "Service didn't come up; see /var/log/cookbooks.log"; tail -n 20 /var/log/cookbooks.log; exit 1; }
  sleep 1
done

echo "==> Taking a first backup"
/usr/local/bin/app-backup || echo "    (backup reported a problem; see /var/log/app-ops.log)"

IP=$(ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1 | head -n1)
echo
[ "$RELEASE" = 1 ] && echo "Cookbook Collection is deployed by ha-deploy ($APP_DIR/current -> $(readlink "$APP_DIR/current")): this run only added missing settings and the ops jobs. Upgrades come from merges to main."
echo "Cookbook Collection is running:  http://$IP:$PORT/"
echo "Health: $(wget -qO- http://127.0.0.1:$PORT/healthz)"
DL=$(wget -qO- "http://127.0.0.1:$PORT/admin/api/dinnerlog?force=1" 2>/dev/null | sed -n 's/.*"available": *\(true\|false\).*/\1/p' | head -n1)
echo "Dinner Log link: ${DL:-unknown}"
[ -n "${ADDED:-}" ] && echo "New settings added:${ADDED}"
grep -q '^ANTHROPIC_API_KEY=\(""\|'\'''\''\)\?$' "$CONF" && echo "  - Photo import is off until you set ANTHROPIC_API_KEY in $CONF"
grep -q '^HA_URL=\(""\|'\'''\''\)\?$' "$OPS_CONF" && echo "  - Health alerts are off until you set HA_URL in $OPS_CONF"
grep -q '^HA_WEBHOOK_ID=\(""\|'\'''\''\)\?$' "$OPS_CONF" && echo "  - Health alerts also need HA_WEBHOOK_ID in $OPS_CONF (the HA automation's webhook)"
grep -q '^DINNERLOG_API_URL=\(""\|'\'''\''\)\?$' "$CONF" && echo "  - Cooking history is off until you set DINNERLOG_API_URL and DINNERLOG_TOKEN in $CONF"
grep -q '^EBAY_CLIENT_ID=\(""\|'\'''\''\)\?$' "$CONF" && echo "  - The Wanted list's eBay price watch is off until you set EBAY_CLIENT_ID and EBAY_CLIENT_SECRET in $CONF"
grep -q '^DINNERLOG_URL=\(""\|'\'''\''\)\?$' "$CONF" && echo "  - 'Log this dinner' links are off until you set DINNERLOG_URL in $CONF"
# same wording as the nightly warning (app-backup prints it, or nothing when images are covered or absent)
if msg=$(/usr/local/bin/app-backup --check-images); then echo "  - Warning: $msg"; fi
echo "  - Private MCP: https://<your public address>/mcp with header 'Authorization: Bearer <MCP_TOKEN>'"
echo "    (or read-only /mcp/<MCP_TOKEN> for clients that can't send headers); the token is MCP_TOKEN in $CONF"
case " ${ADDED:-} " in
  *" MCP_WRITE "*) if [ "$UPGRADE" = 1 ]; then echo "  - The private MCP is now read-only until you set MCP_WRITE=1 in $CONF (write tools need the Bearer header)"; fi ;;
esac
echo "Config: $CONF, $OPS_CONF   Backups: /var/backups/apps   Logs: /var/log/cookbooks.log, /var/log/app-ops.log (rotated by logrotate: $LOGROTATE_CONF)"
echo "Restore the database from a backup: app-restore --list, then app-restore --dry-run <snapshot>, then app-restore <snapshot>"
if grep -Eq "^LAN_EDIT=[\"']?1[\"']?[[:space:]]*(#.*)?$" "$CONF"; then
  echo
  echo "!!  LAN editing is ON (LAN_EDIT=1 in $CONF): any device in LAN_CIDRS can edit at"
  echo "!!  http://$IP:$PORT/admin without signing in. Cross-site and DNS-rebinding edits are now refused,"
  echo "!!  and LAN edits need the IP (or a LAN_HOSTS name) in the URL. To edit only through Cloudflare"
  echo "!!  Access, set LAN_EDIT=0 (and BIND=127.0.0.1 if cloudflared runs here), then: rc-service cookbooks restart"
fi
exit 0
