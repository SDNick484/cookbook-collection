#!/bin/sh
# CI: rehearse ha-deploy's release mode against this repo, with the real deployer, in a
# throwaway Alpine container of the deploy host's release.
#
#   docker run --rm -v "$PWD":/src:ro alpine:3.24 sh /src/deploy/rehearse.sh
#
# It installs ha-deploy (pinned below), then:
#   0. builds the one-file installer and runs it (the plain install), and puts a marker in the
#      settings, in the data folder, and in the database; /healthz reports the commit under test (A)
#   1. adopts the running install into release mode at A: the build runs unprivileged, the
#      service restarts from /opt/cookbooks/current, and the markers survive
#   2. deploys a second commit (B) and sees /healthz report B
#   3. deploys a commit that cannot start (C) and sees the deployer put B back by itself
#   4. removes what the plain install left in /opt/cookbooks and checks a restart still serves B,
#      and that everything else that works on the app still does: the backup, health, and log
#      rotation jobs, app-restore, and the importer command from the README
#   5. runs the installer again and checks it left the releases and the service alone, and
#      still added a missing setting and a missing job
# After every step it checks that the root jobs the installer put in /etc/periodic are still the
# installer's. Prints "ALL OK" last. It tests the commit that is checked out (HEAD), not
# uncommitted changes.
# What it cannot show: OpenRC as PID 1, the real network, and the real settings and data.
#
# Only for a throwaway container: it installs packages, creates users, and deletes files under
# /opt/cookbooks. It refuses to run anywhere that has no /src mount or already has the app.
set -eu

# The ha-deploy commit this was written against (0.7.2: the first that leaves cron jobs it did not
# generate, such as this app's nightly backup, alone). Bump it with the contract.
HA_DEPLOY_REPO=https://github.com/SDNick484/ha-deploy
HA_DEPLOY_SHA=97eff1b2e54ae70849af477508f13718a7f8090d

ID=cookbooks
SERVICE=cookbooks
SVC_USER=cookbooks
DEST=/opt/cookbooks
CONF=/etc/conf.d/cookbooks
DATA=/var/lib/cookbooks
DB=$DATA/cookbooks.db
HEALTH=http://127.0.0.1:8767/healthz
CHECKOUT=/srv/apps/cookbook-collection
ORIGIN=/srv/origin/cookbook-collection.git
WORK=/srv/origin/work
STATE=/var/lib/ha-deploy-status/$ID.json
INITD=deploy/cookbooks.initd
INSTALLER=/tmp/app/dist/setup-cookbooks.sh
SNAPSHOTS=/var/backups/apps

step() { printf '\n==== %s\n' "$*"; }
dump() {
	# shellcheck disable=SC2012  # newest first; the names are the deployer's own, with no odd characters
	for f in $(ls -t /var/log/ha-deploy/$ID/*.log 2>/dev/null | head -n 2); do
		printf '\n---- %s\n' "$f"; tail -n 60 "$f"
	done
	[ -f /var/log/cookbooks.log ] && { printf '\n---- service log\n'; tail -n 30 /var/log/cookbooks.log; }
	[ -f /var/log/app-ops.log ] && { printf '\n---- ops log\n'; tail -n 20 /var/log/app-ops.log; }
	[ -f "$STATE" ] && { printf '\n---- %s\n' "$STATE"; cat "$STATE"; }
	return 0
}
fail() {
	printf '\nFAIL: %s\n' "$*" >&2
	echo "::error title=Release rehearsal failed::$*"
	dump
	exit 1
}
ok() { printf 'ok: %s\n' "$*"; }
as_deploy() { su -s /bin/sh deploy -c "cd / && $*"; }
git_deploy() { as_deploy "git -c user.name=Rehearsal -c user.email=rehearsal@example.com $*"; }
health_commit() {
	curl -s -m 5 "$HEALTH" 2>/dev/null |
		python3 -c 'import json, sys; print(json.load(sys.stdin).get("commit") or "")' 2>/dev/null || true
}
wait_commit() {
	for _ in $(seq 100); do [ "$(health_commit)" = "$1" ] && return 0; sleep 0.2; done
	return 1
}
state() { python3 -c 'import json, sys; print(eval(sys.argv[2], {"s": json.load(open(sys.argv[1]))}))' "$STATE" "$1"; }
# sqlite3 as the service user, like the app: a root-owned -wal or -shm would lock the service out.
q() { su-exec $SVC_USER sqlite3 -cmd '.timeout 30000' "$DB" "$1"; }
# The app runs on the system gunicorn and Python, with no venv, so the interpreter path is the
# same for the plain install and for every release. What tells them apart is where gunicorn
# runs: its --chdir argument, and the directory that resolved to when it started.
is_gunicorn() { tr '\0' ' ' <"/proc/$1/cmdline" 2>/dev/null | grep -q '^[^ ]*python[^ ]* .*gunicorn.* app:app'; }
# The pid of gunicorn's master, from /proc: busybox ps cuts long command lines short. The
# supervisor's own command line also holds gunicorn's arguments, so match the interpreter; the
# workers are forks with the master's command line, so take the one whose parent is not gunicorn.
server_pid() {
	for d in /proc/[0-9]*; do
		pid=${d#/proc/}
		is_gunicorn "$pid" || continue
		parent=$(awk '/^PPid:/ { print $2 }' "$d/status" 2>/dev/null) || continue
		if [ -n "$parent" ] && ! is_gunicorn "$parent"; then
			echo "$pid"
			return 0
		fi
	done
	return 0
}
# The value of gunicorn's --chdir argument.
server_chdir() {
	pid=$(server_pid)
	[ -n "$pid" ] || return 0
	tr '\0' '\n' <"/proc/$pid/cmdline" | sed -n '/^--chdir$/{n;p;q;}'
}
# The directory gunicorn really runs in (current resolved to a release when it started). Read
# as the service user: without CAP_SYS_PTRACE, root may not read another user's /proc/<pid>/cwd.
server_cwd() {
	pid=$(server_pid)
	[ -n "$pid" ] || return 0
	su-exec $SVC_USER readlink "/proc/$pid/cwd" 2>/dev/null || true
}
runs_from() {   # runs_from CHDIR CWD
	[ "$(server_chdir)" = "$1" ] && [ "$(server_cwd)" = "$2" ]
}
where() { echo "--chdir '$(server_chdir)' in '$(server_cwd)'"; }
markers() {
	grep -q '^# rehearsal marker$' $CONF || fail "$1 lost the marker in $CONF"
	[ "$(cat $DATA/marker)" = marker ] || fail "$1 lost the marker in $DATA"
	[ "$(q "SELECT value FROM meta WHERE key='rehearsal'")" = marker ] || fail "$1 lost the marker in the database"
}
# The backup, health, and log rotation jobs run as root and cover other apps too, so they are not
# in the manifest: they are the installer's copies, and nothing the deployer does may remove or
# change them.
ops_jobs() {
	[ "$(readlink /etc/periodic/daily/app-backup)" = /usr/local/bin/app-backup ] || fail "$1 removed or changed /etc/periodic/daily/app-backup"
	cmp -s /usr/local/bin/app-backup /src/ops/app-backup || fail "$1 removed or changed /usr/local/bin/app-backup"
	cmp -s /etc/periodic/15min/app-health /src/ops/app-health || fail "$1 removed or changed /etc/periodic/15min/app-health"
	cmp -s /usr/local/bin/app-notify /src/ops/app-notify || fail "$1 removed or changed /usr/local/bin/app-notify"
	cmp -s /usr/local/bin/app-restore /src/ops/app-restore || fail "$1 removed or changed /usr/local/bin/app-restore"
	[ -x /etc/periodic/15min/app-health ] || fail "$1 left /etc/periodic/15min/app-health not executable"
	cmp -s /etc/periodic/daily/logrotate /tmp/logrotate.job || fail "$1 removed or changed /etc/periodic/daily/logrotate"
	cmp -s /etc/logrotate.d/cookbooks /tmp/logrotate.installed || fail "$1 removed or changed /etc/logrotate.d/cookbooks"
}
# The names in a directory, hidden ones too, sorted, on one line.
names() { find "$1" -mindepth 1 -maxdepth 1 | sed 's|.*/||' | sort | tr '\n' ' '; }
# Everything about the releases that the installer must not change.
releases_print() {
	readlink $DEST/current
	find $DEST/releases -exec stat -c '%n %F %s %Y %a %U:%G' {} + | sort
}

[ -d /src/deploy ] || { echo "No /src: run this in the container shown at the top of this file."; exit 1; }
[ ! -e /opt/cookbooks ] && [ ! -e /var/lib/cookbooks ] || { echo "This machine already has the app: the rehearsal is only for a throwaway container."; exit 1; }

step "What the host already has: OpenRC, git, curl"
apk add --no-cache openrc git curl su-exec python3 >/dev/null
# OpenRC in a container: it needs to believe it has booted, and that the network (which the
# service `need`s) is provided by the host
printf 'rc_sys="docker"\nrc_provide="loopback net"\n' >>/etc/rc.conf
mkdir -p /run/openrc /etc/logrotate.d && touch /run/openrc/softlevel

step "ha-deploy at ${HA_DEPLOY_SHA%"${HA_DEPLOY_SHA#???????}"}"
git clone -q "$HA_DEPLOY_REPO" /tmp/ha-deploy
git -C /tmp/ha-deploy -c advice.detachedHead=false checkout -q "$HA_DEPLOY_SHA"
sh /tmp/ha-deploy/install.sh >/tmp/ha-deploy-install.log 2>&1 || { cat /tmp/ha-deploy-install.log; fail "ha-deploy's install.sh failed"; }

step "The repo: A is the commit under test, B is a good change, C cannot start"
A=$(git -c safe.directory=/src -C /src rev-parse HEAD)
install -d -o deploy -g deploy /srv/origin /srv/apps
git -c safe.directory='*' clone -q --bare file:///src "$ORIGIN"
chown -R deploy:deploy "$ORIGIN"
git_deploy "clone -q $ORIGIN $WORK"
git_deploy "-C $WORK checkout -q -B main $A"
as_deploy "echo '# rehearsal: release B' >>$WORK/app.py"
git_deploy "-C $WORK commit -q -am B"
B=$(as_deploy "git -C $WORK rev-parse HEAD")
as_deploy "echo 'raise SystemExit(\"rehearsal: release C cannot start\")' >$WORK/app.py"
git_deploy "-C $WORK commit -q -am C"
C=$(as_deploy "git -C $WORK rev-parse HEAD")
git_deploy "-C $WORK push -q -f $ORIGIN $A:refs/heads/main"
git_deploy "clone -q -b main $ORIGIN $CHECKOUT"
echo "A=$A B=$B C=$C"

step "0. the plain install (dist/setup-cookbooks.sh), running, with a marker in the settings and in the data"
cp -R /src /tmp/app   # the installer is built into dist/, and /src is read-only
sh /tmp/app/installer/build.sh >/dev/null
sed -n '/^__PAYLOAD_BELOW__$/q;p' $INSTALLER | grep -q "$INITD" ||
	fail "the installer does not install the tracked init script"
sh $INSTALLER >/tmp/setup-0.log 2>&1 || { cat /tmp/setup-0.log; fail "the installer failed"; }
echo '# rehearsal marker' >>$CONF
su-exec $SVC_USER sh -c "echo marker >$DATA/marker"
q "INSERT OR REPLACE INTO meta(key, value) VALUES ('rehearsal', 'marker')"
wait_commit "$A" || fail "the plain install does not report A on $HEALTH ('$(health_commit)')"
curl -s -m 5 "$HEALTH" | grep -Eq '"ok": *true' || fail "the plain install's $HEALTH does not say ok: $(curl -s -m 5 "$HEALTH")"
runs_from $DEST $DEST || fail "the plain install runs gunicorn with $(where)"
[ "$(stat -c '%U:%G %a' $DEST)" = "root:root 755" ] || fail "$DEST is $(stat -c '%U:%G %a' $DEST), not root:root 755"
cmp -s /etc/init.d/$SERVICE /src/$INITD || fail "/etc/init.d/$SERVICE is not $INITD"
# A host that was installed before this change has the installer's older init script, which
# differs from the tracked one: adoption has to replace it.
echo '# rehearsal: an older init script' >>/etc/init.d/$SERVICE
cp /etc/logrotate.d/cookbooks /tmp/logrotate.installed
cp /etc/periodic/daily/logrotate /tmp/logrotate.job
ops_jobs "the installer"
grep -q 'deploy/check-prices.sh' /etc/periodic/daily/cookbooks-check-prices || fail "the installer did not write the price check job"
ok "the installer's service runs from $DEST and reports A"

step "1. adopt at A, over the running plain install"
cat >/etc/ha-deploy/projects.conf <<REG
$ID name="Cookbook Collection" mode=release repo=SDNick484/cookbook-collection src=$CHECKOUT dest=$DEST service=$SERVICE user=$SVC_USER health=$HEALTH
REG
/opt/ha-deploy/bin/ha-deploy-root sync-doas
as_deploy "ha-deploy manifest-check $CHECKOUT/deploy/app.toml --project $ID" || fail "deploy/app.toml is outside the registry pins"
as_deploy "ha-deploy adopt $ID --sha $A" || fail "adopt failed"
wait_commit "$A" || fail "health reports '$(health_commit)' after adopt, expected A"
[ "$(readlink -f $DEST/current)" = "$DEST/releases/$A" ] || fail "current points at $(readlink -f $DEST/current)"
runs_from $DEST/current "$DEST/releases/$A" || fail "after adopt gunicorn runs with $(where)"
[ "$(state 's["result"]')" = adopted ] || fail "state file result is $(state 's["result"]')"
markers adopt
ops_jobs adopt
[ "$(sed -n 1p $DEST/current/COMMIT)" = "$A" ] || fail "COMMIT in the release is not A"
[ ! -e $DEST/current/venv ] || fail "the release has a venv"
cmp -s /etc/init.d/$SERVICE $DEST/current/$INITD || fail "adopt did not install the release's init script"
# The release holds exactly what deploy/release-files lists, plus what the deployer adds.
want=$( { grep -v -e '^#' -e '^$' /src/deploy/release-files; echo COMMIT; echo .ha-deploy; echo deploy; } | sort | tr '\n' ' ')
[ "$(names $DEST/current/)" = "$want" ] || fail "the release holds '$(names $DEST/current/)', expected '$want'"
ok "adopted: the service runs releases/A, health reports A, and the markers survive"

step "2. deploy B"
git_deploy "-C $WORK push -q $ORIGIN $B:refs/heads/main"
as_deploy "ha-deploy run $ID deploy" >/dev/null || fail "deploy of B failed"
wait_commit "$B" || fail "health reports '$(health_commit)', expected B"
runs_from $DEST/current "$DEST/releases/$B" || fail "after B gunicorn runs with $(where)"
[ "$(state '(s["result"], s["running"], s["previous"])')" = "('deployed', '$B', '$A')" ] || fail "state file after B: $(state 's')"
loose=$(find $DEST/releases $DEST/current ! -type l \( ! -user root -o -perm -0020 -o -perm -0002 \) | head -n 5)
[ -z "$loose" ] || fail "not root-owned, or writable by others, in a release: $loose"
markers "the deploy of B"
ops_jobs "the deploy of B"
ok "deployed B: health reports B from releases/B"

step "3. deploy C, which cannot start: the deployer must put B back"
git_deploy "-C $WORK push -q $ORIGIN $C:refs/heads/main"
if as_deploy "ha-deploy run $ID deploy" >/dev/null; then fail "deploy of C reported success"; fi
wait_commit "$B" || fail "health reports '$(health_commit)' after the rollback, expected B"
runs_from $DEST/current "$DEST/releases/$B" || fail "after the rollback gunicorn runs with $(where)"
[ "$(state 's["result"]')" = rolled_back ] || fail "state file result is $(state 's["result"]')"
[ "$(state '"'"$C"'" in s["bad"]')" = True ] || fail "C is not on the state file's bad list"
markers "the rollback"
ops_jobs "the rollback"
ok "C was rolled back: health reports B, C is marked bad, and the markers survive"

step "4. without what the plain install left in $DEST: a restart, the root jobs, app-restore, and the importer"
# The path is spelled out, not taken from a variable: this is the one place that deletes a tree.
find /opt/cookbooks -mindepth 1 -maxdepth 1 ! -name releases ! -name current -exec rm -rf {} +
[ "$(names $DEST)" = "current releases " ] || fail "$DEST holds: $(names $DEST)"
rc-service $SERVICE restart >/dev/null
wait_commit "$B" || fail "after a restart health reports '$(health_commit)', expected B"
runs_from $DEST/current "$DEST/releases/$B" || fail "after a restart gunicorn runs with $(where)"
ok "the service needs only $DEST/current"

# Each root job, run once the way cron runs it.
touch /tmp/before-jobs
sleep 1
/etc/periodic/daily/app-backup || fail "the nightly backup job failed"
snap="$SNAPSHOTS/$(date +%Y-%m-%d)/cookbooks-cookbooks.db.gz"
[ "$snap" -nt /tmp/before-jobs ] || fail "the nightly backup job left no new snapshot at $snap"
gzip -t "$snap" || fail "the nightly backup job's snapshot $snap is not a gzip file"
rm -f /var/lib/app-ops/health/cookbooks.state
/etc/periodic/15min/app-health || fail "the health job failed"
[ "$(cat /var/lib/app-ops/health/cookbooks.state 2>/dev/null)" = up ] || fail "the health job does not see the app as up"
/etc/periodic/daily/logrotate || fail "the log rotation job failed"
logrotate -f /etc/logrotate.conf || fail "a forced log rotation failed"
# shellcheck disable=SC2012  # the rotated copy is cookbooks.log.1, or cookbooks.log-<date> with dateext
[ -n "$(ls /var/log/cookbooks.log.* /var/log/cookbooks.log-* 2>/dev/null | head -n 1)" ] || fail "the gunicorn log was not rotated"
wait_commit "$B" || fail "after a log rotation health reports '$(health_commit)', expected B"
ok "the backup, health, and log rotation jobs work"

# The price check is the manifest's own [[cron]] job: ha-deploy's wrapper replaced the installer's. With no
# eBay settings it does nothing; with (made-up) ones and no watched book it opens the database, asks eBay
# nothing, and logs one line.
grep -q '^# Generated by ha-deploy-root apply-system for cookbooks\.' /etc/periodic/daily/cookbooks-check-prices \
	|| fail "/etc/periodic/daily/cookbooks-check-prices is not ha-deploy's job"
/etc/periodic/daily/cookbooks-check-prices || fail "the price check job failed with no eBay settings"
printf 'EBAY_CLIENT_ID="rehearsal"\nEBAY_CLIENT_SECRET="rehearsal"\n' >>$CONF
/etc/periodic/daily/cookbooks-check-prices || fail "the price check job failed"
sed -i '/^EBAY_CLIENT_\(ID\|SECRET\)="rehearsal"$/d' $CONF
grep -q 'check-prices: 0 checked' /var/log/cookbooks.log || fail "the price check job logged no run line"
ok "the price check job runs from $DEST/current as $SVC_USER"

# app-restore stops the service, swaps the database, and starts the service again.
q "UPDATE meta SET value='changed' WHERE key='rehearsal'"
/usr/local/bin/app-restore --dry-run latest >/tmp/restore-plan.log 2>&1 || { cat /tmp/restore-plan.log; fail "app-restore --dry-run failed"; }
[ "$(q "SELECT value FROM meta WHERE key='rehearsal'")" = changed ] || fail "app-restore --dry-run changed the database"
/usr/local/bin/app-restore latest >/tmp/restore.log 2>&1 || { cat /tmp/restore.log; fail "app-restore failed"; }
wait_commit "$B" || fail "after app-restore health reports '$(health_commit)', expected B"
runs_from $DEST/current "$DEST/releases/$B" || fail "after app-restore gunicorn runs with $(where)"
markers "app-restore"
ok "app-restore puts the snapshot back and the service returns on B"

# The README's "Restore from a JSON export" commands, as it gives them (a dry run of an empty export).
CD_LINE='cd /opt/cookbooks/current 2>/dev/null || cd /opt/cookbooks'
grep -qxF "$CD_LINE" /src/README.md || fail "the README no longer has the importer's line: $CD_LINE"
echo '{"version": 1, "books": [], "recipes": []}' >/tmp/export.json
rc-service $SERVICE stop >/dev/null
(
	eval "$CD_LINE"
	[ "$(pwd -P)" = "$DEST/releases/$B" ] || { echo "the README's cd line went to $(pwd -P)"; exit 1; }
	DATA_DIR=$DATA python3 -m importer /tmp/export.json --dry-run
) >/tmp/importer.log 2>&1 || { cat /tmp/importer.log; fail "the importer command from the README failed"; }
grep -q "Importing into $DB (dry run)" /tmp/importer.log || { cat /tmp/importer.log; fail "the importer did not open $DB"; }
rm -f /var/lib/cookbooks/cookbooks.db-wal /var/lib/cookbooks/cookbooks.db-shm
chown -R $SVC_USER:$SVC_USER /var/lib/cookbooks
rc-service $SERVICE start >/dev/null
wait_commit "$B" || fail "after the importer health reports '$(health_commit)', expected B"
markers "the importer's dry run"
ok "the importer runs from $DEST/current"

step "5. the installer again, on the adopted app"
# It must still add what is missing: take away one setting, one job, and the restore command.
sed -i '/^CHANGES_KEEP_DAYS=/d' $CONF
rm -f /etc/periodic/15min/app-health /usr/local/bin/app-restore
copies=$(find $SNAPSHOTS -maxdepth 1 -name 'cookbooks-before-upgrade-*' | wc -l)
before=$(releases_print)
pid=$(server_pid)
[ -n "$pid" ] || fail "no gunicorn master is running before the installer"
sh $INSTALLER >/tmp/setup-5.log 2>&1 || { cat /tmp/setup-5.log; fail "the installer failed on an adopted host"; }
grep -q 'deployed by ha-deploy' /tmp/setup-5.log || { cat /tmp/setup-5.log; fail "the installer did not say the app is deployed by ha-deploy"; }
[ "$(releases_print)" = "$before" ] || fail "the installer changed $DEST/releases or $DEST/current"
[ "$(names $DEST)" = "current releases " ] || fail "the installer unpacked into $DEST: $(names $DEST)"
[ "$(stat -c '%U:%G %a' $DEST)" = "root:root 755" ] || fail "$DEST is $(stat -c '%U:%G %a' $DEST), not root:root 755"
cmp -s /etc/init.d/$SERVICE $DEST/current/$INITD || fail "the installer replaced the init script"
[ "$(server_pid)" = "$pid" ] || fail "the installer restarted the service"
grep -q '^CHANGES_KEEP_DAYS="180"$' $CONF || fail "the installer did not add the missing setting"
[ "$(find $SNAPSHOTS -maxdepth 1 -name 'cookbooks-before-upgrade-*' | wc -l)" = "$copies" ] || fail "the installer took a pre-upgrade copy of the database though it upgraded nothing"
ops_jobs "the installer, on an adopted host,"
wait_commit "$B" || fail "after the installer health reports '$(health_commit)', expected B"
markers "the installer"
ok "the installer left the releases, the init script, and the running service alone, and added what was missing"

rc-service $SERVICE stop >/dev/null
printf '\nALL OK\n'
