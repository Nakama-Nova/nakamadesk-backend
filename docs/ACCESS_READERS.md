# Staff credentials, readers and the scan

One person, one card, two ways to read it: the **QR** printed on it and the **RFID chip** inside it.
Both are rows in `staff_credentials` (kind `qr` / `rfid`); only a sha256 of the secret or chip
number is stored. A person can hold several; a lost one is revoked (never deleted), so the log
still points at it. The QR carries only an opaque code (`nkm1.…`): name, role and pay stay on the server.

**People side** (`people:user:update`, place-aware like the card routes)
- `POST /people/users/{id}/card` new QR (replaces the old one; code shown once). `DELETE` cancels it.
- `POST /people/users/{id}/credentials/rfid {uid}` links a chip (any format: `04:A3:1F:9B`, `04a31f9b`).
  A chip belongs to one person at a time (409); a revoked chip can be given to someone else.
- `GET /people/users/{id}/credentials`, `DELETE /people/users/{id}/credentials/{cid}` list / cancel one.

**Readers** (`access:reader:manage`, owner by default)
- `POST /access/readers {name, plant_unit_id}` returns a token **once** (`nkr1.…`; only its hash is kept).
- `POST /access/readers/{id}/switch?on=false` cuts a lost reader off at once. `GET /access/events` is the log.

**The scan** `POST /access/scan` with header `X-Reader-Token` and `{kind: "qr"|"rfid", credential}`:
marks the person present at the reader's place for today (same wage and one-record-a-day rules as every
other attendance path) and logs it. The body of the answer is `{result, name}` with result one of
`marked`, `already_marked`, `unknown`, `revoked`, `inactive`, so a reader can show a light. 401 only for
an unknown or switched-off reader.

`/attendance/scan` (a manager's phone or the desktop, with GPS) still works and now reads the same table.
`users.card_hash` is no longer used (the migration copied it into `staff_credentials`); drop it later.

Not done: opening doors. Today every scan is attendance. Room access needs rooms, a permission such as
`access:room:enter` scoped to a room, an allow/deny answer to the door controller, and an offline list for it.
Readers are not rate-limited yet.
