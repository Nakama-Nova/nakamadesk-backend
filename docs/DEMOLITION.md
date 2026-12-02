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

Not yet: photos and tags, selling from the list on the counter bill, sending teak into the timber
depot, deposit and instalment reminders, phone entry on site. Money received is not yet in the
profit report.
