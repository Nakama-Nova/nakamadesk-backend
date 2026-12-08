# Timber depot (slice 1: lots and the yard)

The depot holds timber as **lots**: logs, or sawn pieces of one size. Raw materials stay as they
are (a name, a unit, a stock total); a lot is the individual stack in the yard with its own
species, grade, size, seasoning, papers and cost.

**Volume** is in cubic feet (cft), shown also in cubic metres (35.3147 cft = 1 m3).
- Sawn: `length (ft) x width (in) x thickness (in) / 144`, per piece, times pieces.
- Log: the quarter-girth rule, `(girth (in) / 4)^2 x length (ft) / 144`. This is the common trade
  rule; it reads low against the true cylinder, so the lot says it is a log measurement.
- `GET /timber/measure` previews a lot's volume before it is booked in.

| Route | Needs | What |
|---|---|---|
| `GET/POST/PUT /timber/species`, `/timber/grades` | read / `timber:master:write` (everywhere) | The masters |
| `POST /timber/lots` | `timber:lot:receive` at that yard | Book a lot in. Code `TL-000123`. Ledger starts with `receive` |
| `GET /timber/lots` | `timber:lot:read` | Yards you may see; filters place, species, status, seasoning, code. Oldest first. `permit_expired` flags papers past their date |
| `GET /timber/lots/{id}` | read | The lot with its full ledger |
| `POST .../move` | `timber:lot:move` at both ends | Another bay or yard |
| `POST .../issue`, `.../write-off` | `timber:lot:issue` | Take pieces out (the note says which job, or why). The last piece takes the exact remaining cft |
| `POST .../convert` | `timber:lot:issue` | Saw logs into sawn lots (see below) |
| `POST .../adjust` | `timber:lot:issue` | A stock count: set the pieces, with the reason |
| `POST .../seasoning` | `timber:lot:move` | green, air dried, kiln dried (date kept) |
| `GET /timber/summary` | read | cft and pieces by species and yard |

Every change writes a `timber_movements` row, so a lot's pieces and cft always equal the sum of
its ledger. Manager runs the depot; the achari (carpenter) can look. Place-aware: a depot manager
sees and works only their own yard. Migration `b0d1e2f3a4c6`.

**Sawing logs.** `convert` takes some pieces of a log lot and a list of the sizes that came out
(pieces, length, width, thickness; grade and bay if they differ). Each size becomes a sawn lot with
the log's species, place, seasoning, supplier and permit, and `source_lot_id` naming the log. The
sawn volume cannot be more than the logs taken (by the quarter-girth rule); the difference is waste
and is written on the log's ledger with the new codes. The sawn lots carry the whole cost of the
logs taken, split by volume, and do not count as bought again in profit reports; planks from our own
demolition logs stay in the demolition business. There is no undo: correct a mistake by stock count
or write-off. Migration `f6c2e4a8b0d3`.

**Price list.** `GET/PUT/DELETE /timber/prices` keeps a rate before GST per species, grade, kind
(log or sawn) and unit; a rate with no grade covers every grade that has none of its own. Changing
needs `timber:master:write`; `GET /timber/prices.pdf` prints it. `GET /sales/timber-lots` sends each
lot's rates, so the counter can fill them in. Migration `a7d3f5b9c1e4`.

**E-way bill.** `GET /sales/{id}/eway` says whether a timber bill needs one (worth more than
Rs 50,000; Rs 1,00,000 within Maharashtra and Tamil Nadu; `EWAY_STATE_LIMITS` changes these) and
gives the figures to enter on ewaybillgst.gov.in. `PUT` keeps the vehicle, distance, destination
state and the 12-digit number. `GET /sales/{id}/eway/file` makes the JSON for the portal's bulk
upload (road transport only; cft goes as cubic metres), or says what is missing, including a
destination that disagrees with the tax the bill charged.
Migration `b8d4a6c0e2f5`.

**IGST.** A bill records the GST state the goods go to (`place_of_supply`: sent by the counter,
else the buyer's GSTIN, else the shop's). Another state than the shop's GSTIN puts the whole tax in
`igst_amount`; returns, PDFs, the GST summary and the sales export follow. Bills saved earlier are
unchanged. `GET /sales/tax-state` gives the counter the shop's state. Migration `c9e5b7d1f3a6`.

**Not done yet**
- Lots do not move the raw-material totals or the BOM. Timber for a job is issued from its lot
  (below).
- Valuation into the ledger
  (which would also be where sawing is entered).
- The permit is a number and an expiry date. The forest register (below) is a common layout.

## Timber for production jobs

- `POST /timber/lots/{id}/issue` takes `job_id` (a pending or in-progress job), a `note`, or both.
  `GET /timber/open-jobs` lists the jobs to choose from.
- `POST /timber/lots/{id}/return-from-job` `{"job_id", "pieces"}` brings unused pieces back.
- `GET /production/jobs/{id}/timber`: lots, pieces, cft and cost. Cost is the lot's own cost for
  that volume, shown only with `timber:lot:read`; lots with no cost entered are counted in
  `without_cost`. An offcut lot carries no cost.

## Timber on the counter bill

A sale line is either a product (`item_id`) or timber (`timber_lot_id`):

| field | meaning |
|---|---|
| `quantity` | pieces taken from the lot |
| `unit` | `cft`, `rft` (running foot), `piece` or `kg` |
| `rate` | price per unit, before GST |
| `timber_qty` | units billed; left out it is worked out (kg must be given) |
| `charge`, `charge_note` | cutting, planing, carriage: added before GST |
| `gst_percent` | default 18; confirm per product with the accountant |

- The lot must be at the place the bill is sold from. Pieces and their share of the volume leave
  the lot (ledger kind `sale`). Cancelling the bill puts back exactly that (`sale_return`).
- `GET /sales/timber-lots?place_id=&q=` lists what is in stock, for cashiers without depot rights.
- **Cut to size:** a line may carry `offcut` (`length_ft`, and width / thickness / girth when they
  differ): the pieces leave the lot and the offcut becomes its own lot, never holding more wood
  than left.
- **Returns:** pieces go back into their lot; timber that came back cut is entered as `offcut` on
  the return line. Untick restock for damaged wood. The refund is the share of what was paid for
  the line, charges included.
- A bill with a timber return, or whose offcut has been sold or used, cannot be deleted.
- Not done: offline timber sales, returning part of one piece without measuring it.

## Printing

Both end with signature lines ("Counted and checked by / Yard manager", and "Prepared by" with
the printer's own signature picture if uploaded), on the letterhead.

- `GET /timber/lots.pdf`: the stock list with the same filters as `GET /timber/lots` (place,
  species, status, seasoning, `q`) but no page limit (3000 lots at most), with totals by
  species. Right `timber:lot:read`, only the yards you may see.
- `GET /timber/lots/{id}/ledger.pdf`: one lot's details and every movement, oldest first.

## Forest register

`GET /timber/register.pdf?place_id=&start_date=&end_date=` prints one yard's register: timber
received (with permit and supplier), logs sawn, sawn timber produced, timber sent out (sales with
buyer, vehicle and e-way bill; production; other yards), then returns, offcuts and corrections.
It is read from the lot ledger, so nothing is entered twice. Right `timber:lot:read`.

The yard's licence number: `GET` / `PUT /timber/yards/{place_id}/licence` with
`{"licence_no": "..."}`; changing it needs `timber:master:write`.

This is one common layout, not any state's printed form. Transit permits are not generated; the
permit number kept on each lot is shown.

## Designs on production jobs

- `GET /production/jobs/{id}/designs` lists the designs of the product the job makes: those linked
  to the product and those placed on its parts in the Lab, with where each is carved. A one-off
  piece has none.
- `GET /production/jobs/{id}/designs/{design_id}/image` serves the picture of one of those only.
  Anyone who may see jobs may see these; the rest of the library stays owner and artisan only.

## Bill discounts and GST

A discount is typed as rupees off what the customer pays. The server shares it over the lines and
works GST on what is left (`gst.discount_lines`), so on a discounted bill `sub_total - discount +
tax_total = total_amount`, where `discount` is the amount before GST. Each line keeps its own
`discount`, and its `total_price` and tax are after it. Bills made before this keep their figures:
their lines have no `discount`, and returns and reports share the bill's discount over them as before.
