# Run on the OWNER'S computer, once, to connect the backup to Google Drive.
# With -ForRestore (AWS is gone) it only makes the sign-in file for deploy/restore/restore.sh on
# this computer: use the same Google client and the same backup password as the first time.
# Needs: rclone (winget install Rclone.Rclone), the AWS CLI signed in (aws login), and your own
# Google "Desktop app" client ID and secret (steps in docs/DEPLOY_AWS.md, "Google Drive copy").
# It opens a browser for the Google sign-in, asks for a backup password, and hands the result to
# the server through the private bucket. Nothing is printed or stored in the repository.
param([switch]$ForRestore)
$ErrorActionPreference = "Stop"
$region = "ap-southeast-2"

$tools = if ($ForRestore) { @("rclone") } else { @("rclone", "aws") }
foreach ($tool in $tools) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool is not installed" }
}
if (-not $ForRestore) {
    $bucket = aws cloudformation list-stack-resources --stack-name nakama --region $region `
        --query "StackResourceSummaries[?LogicalResourceId=='AppBucket'].PhysicalResourceId" --output text
    if ($LASTEXITCODE -ne 0 -or -not $bucket) { throw "Could not find the server's bucket. Run 'aws login' and try again." }
}

function Read-Plain($prompt) {
    $secure = Read-Host $prompt -AsSecureString
    (New-Object System.Net.NetworkCredential("", $secure)).Password
}

$clientId = (Read-Host "Google client ID").Trim()
$clientSecret = (Read-Plain "Google client secret").Trim()
Write-Host "`nNow choose the BACKUP PASSWORD. Write it on paper and keep it away from this computer."
Write-Host "Without it nobody, including you, can open the backups."
$password = Read-Plain "Backup password (at least 12 characters, no quotes or backslashes)"
if ($password.Length -lt 12 -or $password -match '["\\]') { throw "That password cannot be used. Run the script again." }
if ($password -cne (Read-Plain "Type it again")) { throw "The two passwords differ. Run the script again." }

# Kept on this computer too: it is how you fetch the backups if the server is gone.
$folder = Join-Path $env:LOCALAPPDATA "VrikshaStudios"
New-Item -ItemType Directory -Force $folder | Out-Null
$conf = Join-Path $folder "backup-rclone.conf"

Write-Host "`nA browser window opens: sign in to the Google account that should hold the backups."
# drive.file: rclone can see only what it made itself, not the rest of your Drive.
rclone --config $conf config create nakama-drive drive client_id=$clientId client_secret=$clientSecret scope=drive.file | Out-Null
if ($LASTEXITCODE -ne 0) { throw "The Google sign-in did not finish." }
rclone --config $conf config create backup crypt remote=nakama-drive:VrikshaBackup password=$password --obscure | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Could not set up the encryption." }

rclone --config $conf mkdir backup:latest
if ($LASTEXITCODE -ne 0) { throw "Google Drive did not accept the sign-in." }
if ($ForRestore) {
    $found = rclone --config $conf lsf backup: -R --files-only --include "*.dump"
    if (-not $found) { throw "No backup can be read. Check that the password and the Google client are the ones used before." }
    Write-Host "`nDone. Copy this file to the new server, then run deploy/restore/restore.sh there:`n  $conf"
    return
}
aws s3 cp $conf "s3://$bucket/setup/rclone.conf" --region $region --only-show-errors
if ($LASTEXITCODE -ne 0) { throw "Could not hand the settings to the server." }

Write-Host "`nDone. The server picks this up at its next backup run (06:00, 12:00, 18:00 or 23:30 India time)."
