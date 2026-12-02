# Casual labour (coolies)

People paid by the day who do not sign in. Not staff accounts, so they never appear in
attendance, leave, letters or statutory pay.

- `GET/POST /labour/workers`, `PUT /labour/workers/{id}`: name, place, day rate, daily or weekly.
- `GET /labour/sheet?place_id=&date=` and `PUT /labour/days`: mark a part of a day (0.5, 1, 1.5, 2;
  0 removes), with another rate or an extra amount. A paid day is fixed.
- `GET /labour/dues`: owed per worker and place. A weekly worker is "due" once the week to
  Saturday is over; either kind can be paid any time.
- `POST /labour/payments`: pays every unpaid day up to a date; recorded as a "Casual Labour"
  expense; cash comes out of the place's open till. `POST /labour/payments/{id}/void` undoes it.
- Rights (`labour:casual:read|mark|write|pay`): owner and manager, place-aware.

**Ask the accountant** whether PF or ESI apply to this labour; nothing here works that out.
Not yet: piece work, advances, a payment slip, scanning a coolie's card.
