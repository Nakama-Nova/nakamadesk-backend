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
