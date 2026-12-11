# Mail to the owner, the staff notice, joining details

**Mail** goes to `ALERT_EMAIL` (default notifications@vrikshastudios.com, which forwards to the
owner), from `EMAIL_FROM`. Instant: a deleted bill, a till closed short, statutory rates or tax
tables changed, five failed sign-ins for one name in a day, attendance marked off site. Evening
digest after 8 pm India time. Queued in `owner_mail`, sent by a loop in the API process, retried
with a growing wait. `ALERTS_ENABLED=false` stops it.

**Server alerts** (same mail): the disk 85% full, or no database backup for 14 hours. Checked
hourly, mailed once a day while it lasts. A server that is down cannot send mail, so the GitHub
workflow `Uptime` asks `/health/` every 30 minutes while the shop is open (05:37 to 23:37 India
time, not during the night stop). When it fails, GitHub emails whoever last changed its schedule.
GitHub may run it late, and switches it off after 60 days with no commits in the repository.

**Staff notice**: `GET /notice/`, `POST /notice/accept`. Change `staff_notice.VERSION` when the
text changes and everyone is asked again. Have a lawyer read the text. The phone app does not
show it yet.

**Joining details** (`/statutory/details/{user}`, `/statutory/details-missing`): owner and
manager. Aadhaar: last four digits only. PAN, bank account, UAN and ESI numbers are kept in the
database as typed (access-controlled, not separately encrypted) and left out of the activity log.
