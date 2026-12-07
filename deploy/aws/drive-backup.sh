#!/usr/bin/env bash
# Runs ON the instance once a day (systemd timer). Copies what is needed to rebuild the business
# OUTSIDE AWS, into Google Drive: a database dump, every file in the bucket and the server's
# settings. Encrypted before it leaves the server by the rclone "crypt" remote called backup:.
# Does nothing until drive-setup.ps1 has been run on the owner's computer (docs/DEPLOY_AWS.md).
# Look at what it did with:  journalctl -u nakama-drive-backup -n 20
set -euo pipefail
export PATH=$PATH:/snap/bin
H=${NAKAMA_HOME:-/opt/nakama}
. "$H/aws.env"
CONF=$H/rclone.conf
KEEP_DAYS=${DRIVE_BACKUP_KEEP_DAYS:-30}

# The Drive sign-in arrives once, through the private bucket, and is moved off it straight away.
handover="s3://$S3_BUCKET/setup/rclone.conf"
if aws s3 ls "$handover" --region "$AWS_REGION" >/dev/null 2>&1; then
  aws s3 cp "$handover" "$CONF" --region "$AWS_REGION" --only-show-errors
  chmod 600 "$CONF"  # umask is not enough: the downloaded file arrived world-readable in CI
  aws s3 rm "$handover" --region "$AWS_REGION" --only-show-errors
  echo "took the new Google Drive sign-in from the bucket"
fi
[ -f "$CONF" ] || { echo "Google Drive is not set up yet; nothing to do"; exit 0; }
[ -f "$H/use-local-db" ] || exit 0
command -v rclone >/dev/null || apt-get install -y -q rclone || { apt-get update -q && apt-get install -y -q rclone; }
rc() { rclone --config "$CONF" "$@"; }

stamp=$(date -u +%Y%m%dT%H%M%SZ)
umask 077
tmp=$(mktemp -d /var/tmp/nakama-drive.XXXXXX)
trap 'rm -rf "$tmp"' EXIT

(cd "$H/current/deploy/aws" && docker compose --profile localdb exec -T db pg_dump -U nakama -d nakama -Fc --no-owner --no-acl) > "$tmp/db.dump"
size=$(stat -c %s "$tmp/db.dump")
[ "$size" -gt 5000 ] || { echo "dump is only $size bytes; not uploading it" >&2; exit 1; }
rc copyto "$tmp/db.dump" "backup:db/nakama-$stamp.dump"

# app.env holds what was typed on the server by hand (email and other keys); aws.env its names.
(cd "$H" && tar czf "$tmp/settings.tar.gz" aws.env $([ -f app.env ] && echo app.env))
rc copyto "$tmp/settings.tar.gz" "backup:settings/settings-$stamp.tar.gz"

# ponytail: a mirror of the bucket kept on the server's disk, so only new files are fetched; stream
# from S3 with an rclone s3 remote instead if the files ever crowd the 30 GB disk. "copy", never
# "sync": a file deleted by mistake stays in Drive.
mirror=$H/drive-files
mkdir -p "$mirror"
aws s3 sync "s3://$S3_BUCKET" "$mirror" --exclude "db/*" --exclude "setup/*" --region "$AWS_REGION" --only-show-errors
rc copy "$mirror" backup:files

# Only after today's copies are safely there.
rc delete backup:db --min-age "${KEEP_DAYS}d"
rc delete backup:settings --min-age "${KEEP_DAYS}d"
echo "copied to Google Drive: database ($size bytes), settings and files"

ping=$({ sed -n 's/^BACKUP_PING_URL=//p' "$H/app.env" 2>/dev/null || true; } | tr -d '"\r')
[ -z "$ping" ] || curl -fsS -m 20 -o /dev/null "$ping" || echo "ping failed" >&2
