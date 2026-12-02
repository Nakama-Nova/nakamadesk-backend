# Mail to the owner, the staff notice, joining details

**Mail** goes to `ALERT_EMAIL` (default notifications@vrikshastudios.com, which forwards to the
owner), from `EMAIL_FROM`. Instant: a deleted bill, a till closed short, statutory rates or tax
tables changed, five failed sign-ins for one name in a day, attendance marked off site. Evening
digest after 8 pm India time. Queued in `owner_mail`, sent by a loop in the API process, retried
with a growing wait. `ALERTS_ENABLED=false` stops it.

**Staff notice**: `GET /notice/`, `POST /notice/accept`. Change `staff_notice.VERSION` when the
text changes and everyone is asked again. Have a lawyer read the text. The phone app does not
show it yet.

**Joining details** (`/statutory/details/{user}`, `/statutory/details-missing`): owner and
manager. Aadhaar: last four digits only. PAN, bank account, UAN and ESI numbers are kept in the
database as typed (access-controlled, not separately encrypted) and left out of the activity log.
