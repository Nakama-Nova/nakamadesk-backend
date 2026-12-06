# Demolition contracts (step 1)

One old building is one contract. See the design in the desktop repository
(`docs/DEMOLITION_DESIGN.md`).

- `/demolition/buildings` (+ `/{id}/statement`): government or private, who pays whom
  (`we_pay` / `they_pay`), agreed amount, status, the managing place, the accountant's tax note.
- Instalments (`dues`), payments (`price`, `deposit`, `deposit_refund`), costs (load with vehicle
  and trips, machine, permit, fuel, food, other), the list of what came out.
- Coolie days carry `building_id` (`PUT /labour/days`), so labour counts on the building.
- Our price payments and costs are also expenses. Deposits are not. Wrong entries are voided.
- A sold item needs its date, amount, tax and bill or receipt number.
- Rights `demolition:building:read|write`, `demolition:money:write`: owner and manager,
  place-aware.

Not yet: tags, selling from the list on the counter bill, sending teak into the timber
depot, deposit and instalment reminders, phone entry on site. Money received is not yet in the
profit report.

## Agreements (private buildings)

`POST /demolition/buildings/{id}/agreements` starts one from a template; rewrite it with
`PUT /demolition/agreements/{id}`. Whoever drafts `submit`s it. The owner `approve`s (needs
their uploaded signature, `PUT /demolition/my-signature`), `send-back`s, `reopen`s or
`cancel`s. Print `/pdf`, sign on paper, upload to `/signed-copy`.
`GET /demolition/agreements?status=pending` is the approval list. Right to approve:
`demolition:agreement:approve` (owner). See
[the design](superpowers/specs/2026-12-05-demolition-agreements-design.md).

## Printing

Every printout is on the letterhead and ends with signature lines: "Checked by" to sign by
hand, and "Prepared by" with the caller's own uploaded signature picture when they have one
(shared maker: `app/services/report_pdf.py`).

- `GET /demolition/buildings/{id}/statement.pdf` (right `demolition:building:read`,
  place-aware): details, money, instalments, payments, costs (with coolies), what came out,
  the result; the signature block is for the owner or department representative.
- `GET /demolition/buildings.pdf` (read, place-aware): every building, one line each: agreed,
  paid, balance, cash result.
- `GET /demolition/for-sale.pdf` (right to sell, place-aware): the recovered items not yet
  sold, with their estimated worth.
- Timber depot (see TIMBER_DEPOT.md): `GET /timber/lots.pdf` (same filters as the lot list) and
  `GET /timber/lots/{id}/ledger.pdf`.

## Pictures

`POST /demolition/buildings/{id}/photos` (multipart `file`, `stage` before/during/after/item/paper,
`caption`). Place and time are read from the file's own tags when present; a GPS map camera app
must be set to save location in the photo, and messaging apps usually strip it. The first placed
picture sets the building's map point. Pictures are private and resized to at most 2000 px.
`about` on a building holds a short account of it.

**Printed stamps:** when the file has no place, the server reads the stamp printed by the camera
app (Tesseract, installed in the image), including the address with its PIN code, which fills
an empty building address. Reading print off a photo can be wrong: `place_from`
says `stamp`, and `PUT /demolition/photos/{id}/place` takes the printed text to set or correct it.

## Selling and the timber depot

- `POST /demolition/recovered/{id}/to-timber`: a recovered log or timber becomes a depot lot
  (state `in_depot`); what its lot fetches counts on the building.
- A bill line `{"demo_item_id", "quantity": 1, "rate", "demo_qty", "demo_gst"...}` sells all or
  part of a recovered item (part splits it). `demo_gst` is 0 unless given. Needs
  `demolition:building:write`. Deleting the bill unsells it; returns are not supported.
- `GET /demolition/for-sale` lists what is unsold.
- The owner is mailed when an instalment is within three days, and again when overdue.

## Money by business

`GET /reports/business-lines` shows money in, out and the result for shop, timber depot and
demolition. Expenses carry an optional `business`. The profit report now also counts demolition
fees and unbilled recovered sales (`other_income`). Not yet: posting those to the accounts ledger.
