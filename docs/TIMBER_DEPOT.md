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
| `POST .../adjust` | `timber:lot:issue` | A stock count: set the pieces, with the reason |
| `POST .../seasoning` | `timber:lot:move` | green, air dried, kiln dried (date kept) |
| `GET /timber/summary` | read | cft and pieces by species and yard |

Every change writes a `timber_movements` row, so a lot's pieces and cft always equal the sum of
its ledger. Manager runs the depot; the achari (carpenter) can look. Place-aware: a depot manager
sees and works only their own yard. Migration `b0d1e2f3a4c6`.

**Not done yet**
- Lots do not yet move the raw-material totals or the BOM issue to production; an issue is a
  ledger entry with the job named in the note.
- Selling timber (price list, GST invoice, e-way bill), conversion of logs into sawn lots with
  yield and waste, valuation into the ledger, and the desktop depot screen.
- The permit is a number and an expiry date; the depot's statutory in/out register for the forest
  office is a report still to build, and its format depends on the state.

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
- Not done: offline timber sales, returning part of one piece without measuring it, e-way bill.

## Printing

Both end with signature lines ("Counted and checked by / Yard manager", and "Prepared by" with
the printer's own signature picture if uploaded), on the letterhead.

- `GET /timber/lots.pdf`: the stock list with the same filters as `GET /timber/lots` (place,
  species, status, seasoning, `q`) but no page limit (3000 lots at most), with totals by
  species. Right `timber:lot:read`, only the yards you may see.
- `GET /timber/lots/{id}/ledger.pdf`: one lot's details and every movement, oldest first.
