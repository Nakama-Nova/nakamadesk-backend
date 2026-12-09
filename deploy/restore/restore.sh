#!/usr/bin/env bash
# Rebuild the business from the Google Drive backup alone, for when AWS is gone. Needs nothing
# from AWS. See docs/RESTORE.md.
#
#   sudo deploy/restore/restore.sh --sign-in backup-rclone.conf            on a new, blank server
#        ... --day 2026-12-07            take that day's copy from older/ instead of the latest
#   deploy/restore/restore.sh --sign-in backup-rclone.conf --rehearse      practice: same steps,
#        no way out to the internet for the copy, nothing public, email and SMS removed
#   deploy/restore/restore.sh --cleanup                                    remove a rehearsal
set -euo pipefail

die() { echo "STOPPED: $*" >&2; exit 1; }
here=$(cd "$(dirname "$0")" && pwd)
compose_dir=$(cd "$here/../compose" && pwd)
work=${NAKAMA_RESTORE_DIR:-/var/tmp/nakama-restore}
# docker on Windows (Git Bash, for a rehearsal) wants C:/ paths and unchanged container paths
native() { if command -v cygpath >/dev/null; then cygpath -m "$1"; else echo "$1"; fi; }
export MSYS_NO_PATHCONV=1

sign_in= day= rehearse= yes= cleanup=
while [ $# -gt 0 ]; do
  case "$1" in
    --sign-in) sign_in=${2:?}; shift 2 ;;
    --day) day=${2:?}; shift 2 ;;
    --rehearse) rehearse=1; shift ;;
    --yes) yes=1; shift ;;
    --cleanup) cleanup=1; shift ;;
    *) die "unknown option $1" ;;
  esac
done

if [ -n "$cleanup" ]; then
  # only ever the rehearsal's own project: a real restore is called "nakama" and is not touched
  for kind in container volume network; do
    ids=$(docker "$kind" ls -q $([ $kind = container ] && echo -a) --filter label=com.docker.compose.project=nakama-rehearsal)
    [ -z "$ids" ] || docker "$kind" rm $([ $kind = container ] && echo -f) $ids >/dev/null
  done
  rm -rf "$work"
  echo "the rehearsal and its copy of the data are removed"
  exit 0
fi

[ -f "$sign_in" ] || die "give the backup sign-in file: --sign-in backup-rclone.conf (docs/RESTORE.md)"
if [ -z "$rehearse" ]; then
  [ "$(id -u)" = 0 ] || die "run with sudo on the new server"
  [ ! -f "$compose_dir/.env" ] || die "$compose_dir/.env already exists: this computer is already set up"
  command -v docker >/dev/null && command -v rclone >/dev/null \
    || { apt-get update -q && apt-get install -y -q docker.io docker-compose-v2 rclone openssl; }
  project=nakama
  envfile=$compose_dir/.env
else
  project=nakama-rehearsal
  envfile=$work/restore.env
fi
command -v docker >/dev/null || die "docker is not installed"
command -v rclone >/dev/null || die "rclone is not installed"
docker info >/dev/null 2>&1 || die "docker is not running"
if [ -z "$yes" ]; then
  echo "This builds the system on THIS computer from the Google Drive backup${rehearse:+ (practice only)}."
  read -r -p "Type RESTORE to go on: " answer
  [ "$answer" = RESTORE ] || die "nothing was done"
fi

umask 077
mkdir -p "$work"
cp "$sign_in" "$work/rclone.conf"  # rclone refreshes its token in the file; leave the original alone
rc() { rclone --config "$(native "$work/rclone.conf")" "$@"; }
newest() { rc lsf --files-only "backup:$1" 2>/dev/null | LC_ALL=C sort | tail -n 1; }

echo "1/5  fetching the backup from Google Drive"
if [ -n "$day" ]; then
  from=older/database-$day.dump
elif rc lsf --files-only backup:latest 2>/dev/null | grep -qx database.dump; then
  from=latest/database.dump
else
  from=db/$(newest db)  # a backup made before the "latest" layout
fi
rc copyto "backup:$from" "$(native "$work/database.dump")" || die "no database copy at $from (wrong password, or a wrong --day?)"
[ "$(stat -c %s "$work/database.dump")" -gt 5000 ] || die "the database copy is empty (wrong password?)"
if rc lsf --files-only backup:latest 2>/dev/null | grep -qx settings.tar.gz; then
  settings=latest/settings.tar.gz
else
  settings=settings/$(newest settings)
fi
rc copyto "backup:$settings" "$(native "$work/settings.tar.gz")"
tar xzf "$work/settings.tar.gz" -C "$work"
rc copy backup:files "$(native "$work/files")" --exclude "deploy/**"
files=$(find "$work/files" -type f 2>/dev/null | wc -l | tr -d '[:space:]')
echo "     database from $from, $files files"

echo "2/5  writing the settings"
setting() { sed -n "s/^$1=//p" "$work/aws.env" | tail -n 1 | tr -d '"\r'; }
{
  if [ -f "$work/app.env" ]; then
    if [ -n "$rehearse" ]; then
      grep -vE '^(SMTP_|EMAIL_|BREVO_|SMS_|ANTHROPIC_|ALERT|GITHUB_|RAZORPAY|S3_|BACKUP_)' "$work/app.env" || true
    else
      grep -vE '^S3_' "$work/app.env" || true
    fi
    echo
  fi
  echo "ENV=production"
  echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)"
  echo "SECRET_KEY=$(openssl rand -hex 32)"
  echo "CORS_ORIGINS=$(setting CORS_ORIGINS)"
  address=$(setting SITE_ADDRESS)
  if [ -n "$rehearse" ]; then
    echo 'SITE_ADDRESS=:80'
    echo "ALERTS_ENABLED=false"
    echo "ORDER_EMAILS_ENABLED=false"
  else
    echo "SITE_ADDRESS=\"${address//,/, }\""
    # new storage for photos and documents (Cloudflare R2 or any S3-compatible service)
    [ -n "${S3_BUCKET:-}" ] || read -r -p "     New storage bucket name (empty = do this later): " S3_BUCKET
    if [ -n "${S3_BUCKET:-}" ]; then
      [ -n "${S3_ENDPOINT_URL:-}" ] || read -r -p "     Storage endpoint URL: " S3_ENDPOINT_URL
      [ -n "${S3_ACCESS_KEY_ID:-}" ] || read -r -p "     Storage access key ID: " S3_ACCESS_KEY_ID
      [ -n "${S3_SECRET_ACCESS_KEY:-}" ] || { read -r -s -p "     Storage secret key: " S3_SECRET_ACCESS_KEY; echo >&2; }
      printf 'S3_BUCKET=%s\nS3_ENDPOINT_URL=%s\nS3_ACCESS_KEY_ID=%s\nS3_SECRET_ACCESS_KEY=%s\nS3_REGION=auto\n' \
        "$S3_BUCKET" "$S3_ENDPOINT_URL" "$S3_ACCESS_KEY_ID" "$S3_SECRET_ACCESS_KEY"
    fi
  fi
} > "$envfile"

override=$work/restore.yml
printf 'services:\n  api:\n    env_file: ["%s"]\n  migrate:\n    env_file: ["%s"]\n' \
  "$(native "$envfile")" "$(native "$envfile")" > "$override"
# a practice copy holds real customers: with every network internal it can reach no one
[ -z "$rehearse" ] || printf 'networks:\n  edge:\n    internal: true\n' >> "$override"
dc() {
  docker compose -p "$project" --env-file "$(native "$envfile")" \
    -f "$(native "$compose_dir/docker-compose.yml")" -f "$(native "$override")" "$@"
}

echo "3/5  restoring the database"
dc up -d db
for _ in $(seq 1 40); do
  dc exec -T db pg_isready -U nakama -d nakama >/dev/null 2>&1 && break
  sleep 3
done
sql() { dc exec -T db psql -U nakama -d nakama -qAt -v ON_ERROR_STOP=1 -c "$1" | tr -d '\r'; }
[ "$(sql "select count(*) from information_schema.tables where table_schema = 'public'")" = 0 ] \
  || die "this database already has data; a restore never runs over it"
dc exec -T db pg_restore -U nakama -d nakama --no-owner --exit-on-error < "$work/database.dump"

echo "4/5  putting the files into the new storage"
if [ -z "$rehearse" ] && [ -n "${S3_BUCKET:-}" ]; then
  RCLONE_CONFIG_NEW_TYPE=s3 RCLONE_CONFIG_NEW_PROVIDER=Other RCLONE_CONFIG_NEW_ENDPOINT=$S3_ENDPOINT_URL \
    RCLONE_CONFIG_NEW_ACCESS_KEY_ID=$S3_ACCESS_KEY_ID RCLONE_CONFIG_NEW_SECRET_ACCESS_KEY=$S3_SECRET_ACCESS_KEY \
    rc copy "$(native "$work/files")" "new:$S3_BUCKET"
else
  echo "     not done: the files are in $work/files"
fi

echo "5/5  starting the system (the first build takes several minutes)"
dc up -d --build $([ -n "$rehearse" ] && echo api || echo caddy)
for _ in $(seq 1 60); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' "$project-api-1" 2>/dev/null)" = healthy ] && break
  sleep 5
done
[ "$(docker inspect -f '{{.State.Health.Status}}' "$project-api-1" 2>/dev/null)" = healthy ] \
  || die "the system did not start; see: docker logs $project-api-1"
echo "     staff accounts: $(sql 'select count(*) from users')   bills: $(sql 'select count(*) from sales')   buyers: $(sql 'select count(*) from customers')"

if [ -n "$rehearse" ]; then
  echo "REHEARSAL OK: the system came back from the backup. Remove it with: $0 --cleanup"
else
  rm -f "$work/database.dump" "$work/settings.tar.gz" "$work/app.env" "$work/aws.env" "$work/rclone.conf"
  echo "RESTORED. Now, at your domain provider, point these names at this server's public IP:"
  echo "     ${address:-your API name}"
  echo "Staff sign in again, and type the online-payment (Razorpay) keys again."
fi
