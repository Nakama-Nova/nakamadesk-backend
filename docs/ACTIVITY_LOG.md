# Activity log

One line in `activity_log` for every change request (POST, PUT, PATCH, DELETE) by a signed-in
person and for every sign-in attempt: time, person, action, route and ids, result, IP, device,
place, and a position only when the device sends one. The fields sent with a change are kept in
`details` with passwords, codes and tokens blanked, long values cut, and nothing from sign-in or
the assistant. The desktop also reports screens opened and signing out (`POST /activity/seen`).

- Not recorded: reading data (GET), requests with nobody signed in.
- Device headers: `X-Device-Id`, `X-Device-Name`; phones may add `X-Lat`, `X-Lon`.
- The owner binds a device to a place (`PUT /activity/devices/{id}`); later lines carry it.
- Owner only: `activity:log:read`, `activity:device:write`.
- `GET /activity/?day=&user_id=&place_id=&q=&limit=&offset=`; a day is midnight to midnight IST.
- Writing adds a few milliseconds to a change; if it fails, the change still succeeds.
- Lines are kept for 90 days. Older ones are deleted when the server starts and once a day
  (`app/core/activity.prune`). Nothing else is cleared: ledger, `audit_logs` and card scans stay.
- Not yet: the phone app sending position and screens.

Tell staff in writing that their actions are recorded (India's data protection law expects notice).
