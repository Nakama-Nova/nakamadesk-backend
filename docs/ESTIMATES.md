# Estimates

A price worked out for a walk-in enquiry: `timber`, `furniture`, `carving` or `demolition`.
Rules and reasons are in [the design](superpowers/specs/2026-12-08-estimates-design.md).
Rights `sales:estimate:read|write`: owner and manager, since costs and profit show.

| Call | What it does |
|---|---|
| `POST /estimates`, `PUT /estimates/{id}` | Save the lines; returns cost, price, GST, total, expected profit |
| `GET /estimates?kind=&status=` | The list, newest first |
| `POST /estimates/{id}/quotation` | Make the customer's quotation; print `/letters/{letter_id}/pdf` |
| `POST /estimates/{id}/accept` | Make the draft order or the demolition building |
| `POST /estimates/{id}/reject` | Close it |

## A line
`section` (wood, labour, carving, hardware, finish, transport, machine, permit, other, and for
demolition `recovered`), `description`, `quantity`, `unit`, `rate`. Furniture lines may name a
`piece`, which becomes its own row on the quotation and the order. A timber line may send
`species_id`, `grade_id`, `form` and `unit` and leave out the rate to take it from the price list.

## Accepting
- Furniture and carving: `{"expected_delivery": "2027-01-15"}` (optional). The customer is found
  by phone number or added.
- Demolition: `{"place_id", "client_kind"}` for a new building; nothing if the estimate already
  has a `building_id` that is still `quoting`.
- Timber: marked accepted; bill it at the counter.
