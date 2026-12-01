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
