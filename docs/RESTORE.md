# Bringing the business back without AWS

For when the AWS account is blocked or gone. Everything comes from the Google Drive backup and from
GitHub. You lose the work done since the last backup (usually under 7 hours).

## Keep these somewhere safe, now
- The backup password, on paper.
- The Google client ID and secret, with it.
- A copy of `%LOCALAPPDATA%\VrikshaStudios\backup-rclone.conf` on a USB stick, locked away. It opens
  the backup by itself.

Lost the file but have the password, ID and secret? On any Windows computer, with rclone installed
and this repository downloaded, `drive-setup.ps1 -ForRestore` makes it again:

```
powershell -ExecutionPolicy Bypass -File deploy\aws\drive-setup.ps1 -ForRestore
```

## Restore
1. Rent a blank **Ubuntu** server (2 GB memory or more) from any other company, with ports 80 and 443
   open.
2. Make a storage bucket for photos and documents (Cloudflare R2 has a free tier) and an access key
   for it. Allow your website to read from the bucket (CORS).
3. Copy `backup-rclone.conf` to the server, then there:

```
git clone https://github.com/Nakama-Nova/nakamadesk-backend
sudo nakamadesk-backend/deploy/restore/restore.sh --sign-in backup-rclone.conf
```

   Add `--day 2026-12-07` to go back to that day's copy.
4. At your domain provider, point the names the script prints at the new server's IP address.
5. Staff sign in again. Type the Razorpay keys again. SMS codes sent through AWS stop working until
   another provider is set up. Set up backups again for the new server.

The script stops if the database it finds already has data.

## Practise it
On a computer with Docker running and rclone installed (Git Bash on Windows):

```
NAKAMA_RESTORE_DIR=$HOME/nakama-rehearsal deploy/restore/restore.sh --sign-in backup-rclone.conf --rehearse
NAKAMA_RESTORE_DIR=$HOME/nakama-rehearsal deploy/restore/restore.sh --cleanup
```

The practice copy has no way out to the internet and no email or SMS settings, so it cannot write to
anyone. It holds real customer data: run the cleanup when you are done.
