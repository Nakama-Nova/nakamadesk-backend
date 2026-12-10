#!/usr/bin/env bash
# Runs ON the instance four times a day (systemd timer), and when the owner presses "Back up now"
# (nakama-drive-request.timer runs it with --if-requested). Keeps one backup OUTSIDE AWS, in
# Google Drive, encrypted before it leaves the server by the rclone "crypt" remote called backup:
#   latest/  the database and the server's settings, replaced each time
#   files/   one copy of every file in the bucket; nothing is ever deleted there
#   older/   the first database copy of each day, 7 days
# A database copy less than half the size of the last good one goes to held/ instead: something
# may have wiped data. When the smaller size is right:
#   sudo DRIVE_BACKUP_ACCEPT_SMALLER=1 nakama-drive-backup
# Does nothing until drive-setup.ps1 has been run on the owner's computer (docs/DEPLOY_AWS.md).
# Look at what it did with:  journalctl -u nakama-drive-backup -n 20
set -euo pipefail
export PATH=$PATH:/snap/bin
H=${NAKAMA_HOME:-/opt/nakama}
. "$H/aws.env"
CONF=$H/rclone.conf
KEEP_DAYS=${DRIVE_BACKUP_KEEP_DAYS:-7}
only_if_asked=${1:-}

# The Drive sign-in arrives once, through the private bucket, and is moved off it straight away.
handover="s3://$S3_BUCKET/setup/rclone.conf"
if aws s3 ls "$handover" --region "$AWS_REGION" >/dev/null 2>&1; then
  aws s3 cp "$handover" "$CONF" --region "$AWS_REGION" --only-show-errors
  chmod 600 "$CONF"  # umask is not enough: the downloaded file arrived world-readable in CI
  aws s3 rm "$handover" --region "$AWS_REGION" --only-show-errors
  echo "took the new Google Drive sign-in from the bucket"
fi
[ -f "$CONF" ] || { [ -n "$only_if_asked" ] || echo "Google Drive is not set up yet; nothing to do"; exit 0; }
[ -f "$H/use-local-db" ] || exit 0

dc() { (cd "$H/current/deploy/aws" && docker compose --profile localdb "$@"); }
sql() { dc exec -T db psql -U nakama -d nakama -qAt -v ON_ERROR_STOP=1 -c "$1" 2>/dev/null; }

exec 8>"$H/drive-backup.lock"
if [ -n "$only_if_asked" ]; then
  flock -n 8 || exit 0
  asked=$(sql "select count(*) from backup_runs where status='requested'" || echo 0)
  [ "${asked:-0}" -gt 0 ] || exit 0
else
  flock 8
fi
command -v rclone >/dev/null || apt-get install -y -q rclone || { apt-get update -q && apt-get install -y -q rclone; }
rc() { rclone --config "$CONF" "$@"; }

# What the owner sees in the app. Writing it down must never stop a backup.
run=$(sql "update backup_runs set status='running', started_at=now() where id=(select min(id) from backup_runs where status='requested') returning id" || true)
[ -n "$run" ] || run=$(sql "insert into backup_runs (status, started_at) values ('running', now()) returning id" || true)
record() { [ -z "$run" ] || sql "update backup_runs set $1, finished_at=now() where id=$run" >/dev/null || true; }

umask 077
tmp=$(mktemp -d "${TMPDIR:-/var/tmp}/nakama-drive.XXXXXX")
finished=
end() {
  [ -n "$finished" ] || record "status='failed'"
  rm -rf "$tmp"
}
trap end EXIT

stamp=$(date -u +%Y%m%dT%H%M%SZ)
day=$(TZ=Asia/Kolkata date +%Y-%m-%d)
dc exec -T db pg_dump -U nakama -d nakama -Fc --no-owner --no-acl > "$tmp/db.dump"
size=$(stat -c %s "$tmp/db.dump")
[ "$size" -gt 5000 ] || { echo "dump is only $size bytes; not uploading it" >&2; exit 1; }
last=$(rc lsf --files-only --format sp backup:latest 2>/dev/null | sed -n 's/;database\.dump$//p' || true)
smaller=
if [ -n "$last" ] && [ $((size * 2)) -lt "$last" ] && [ -z "${DRIVE_BACKUP_ACCEPT_SMALLER:-}" ]; then
  smaller=1
  rc copyto "$tmp/db.dump" "backup:held/database-$stamp.dump"
else
  rc copyto "$tmp/db.dump" backup:latest/database.dump
  rc lsf --files-only backup:older 2>/dev/null | grep -qx "database-$day.dump" \
    || rc copyto "$tmp/db.dump" "backup:older/database-$day.dump"
  # app.env holds what was typed on the server by hand (email and other keys); aws.env its names.
  (cd "$H" && tar czf "$tmp/settings.tar.gz" aws.env $([ -f app.env ] && echo app.env))
  rc copyto "$tmp/settings.tar.gz" backup:latest/settings.tar.gz
fi

# ponytail: a mirror of the bucket kept on the server's disk, so only new files are fetched; stream
# from S3 with an rclone s3 remote instead if the files ever crowd the 30 GB disk. "copy", never
# "sync": a file deleted by mistake stays in Drive. deploy/ is release packages; GitHub has them.
mirror=$H/drive-files
mkdir -p "$mirror"
aws s3 sync "s3://$S3_BUCKET" "$mirror" --exclude "db/*" --exclude "setup/*" --exclude "deploy/*" --region "$AWS_REGION" --only-show-errors
rc copy "$mirror" backup:files --exclude "deploy/**"
files=$(find "$mirror" -type f ! -path "$mirror/deploy/*" | wc -l | tr -d '[:space:]')

if [ -n "$smaller" ]; then
  finished=1
  record "status='shrunk', db_bytes=$size, files_count=$files"
  echo "the database copy is $size bytes, the last good one $last: latest was NOT replaced" >&2
  exit 1
fi

# Only after this run's copies are safely there. db/ and settings/ are the old daily layout.
rc delete backup:older --min-age "${KEEP_DAYS}d" 2>/dev/null || true
for old in db settings held; do rc delete "backup:$old" --min-age 30d 2>/dev/null || true; done
finished=1
record "status='ok', db_bytes=$size, files_count=$files"
echo "copied to Google Drive: database ($size bytes), settings and $files files"

ping=$({ sed -n 's/^BACKUP_PING_URL=//p' "$H/app.env" 2>/dev/null || true; } | tr -d '"\r')
[ -z "$ping" ] || curl -fsS -m 20 -o /dev/null "$ping" || echo "ping failed" >&2
