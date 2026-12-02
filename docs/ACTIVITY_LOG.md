# Activity log

One line in `activity_log` for every change request (POST, PUT, PATCH, DELETE) by a signed-in
person and for every sign-in attempt: time, person, action, route and ids, result, IP, device,
place, and a position only when the device sends one. Request bodies are never stored.

- Not recorded: looking at screens (GET), requests with nobody signed in.
- Device headers: `X-Device-Id`, `X-Device-Name`; phones may add `X-Lat`, `X-Lon`.
- The owner binds a device to a place (`PUT /activity/devices/{id}`); later lines carry it.
- Owner only: `activity:log:read`, `activity:device:write`.
- `GET /activity/?day=&user_id=&place_id=&q=&limit=&offset=`; a day is midnight to midnight IST.
- Writing adds a few milliseconds to a change; if it fails, the change still succeeds.
- Not yet: clearing lines older than 12 months, sign-out lines, the phone app sending position.

Tell staff in writing that their actions are recorded (India's data protection law expects notice).
