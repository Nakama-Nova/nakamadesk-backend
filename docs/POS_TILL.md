# POS till sessions and the Z-report

A **till session** is one cashier's shift at one counter: opened with the float they counted,
closed with the cash they counted. A place has at most one open session (one till per place; a
partial unique index enforces it). Only places with `has_till` can open one.

| Route | Needs | What |
|---|---|---|
| `POST /pos/sessions` `{plant_unit_id, opening_float}` | `pos:till:open` at that place | Open. 409 if one is open, 422 if the place has no till |
| `GET /pos/sessions/current?plant_unit_id=` | `pos:till:open` | The open till at a place or `null` (the counter asks before selling) |
| `GET /pos/sessions/{id}` | `pos:till:open` (own) or `pos:till:manage` | Session with its X-report (open) or frozen Z-report (closed) |
| `POST /pos/sessions/{id}/cash` `{kind: pay_in/pay_out, amount, reason}` | `pos:till:cash_move` | Cash into or out of the drawer outside a sale |
| `POST /pos/sessions/{id}/close` `{counted_cash, count_breakdown?, note?}` | own, or `pos:till:manage` | Close; returns the Z-report. A difference needs a note; a `count_breakdown` (`{"500": 3}`) must add up |
| `GET /pos/sessions?plant_unit_id=&day=` | `pos:till:manage` | History at the places you manage |

Built-in roles: sales desk gets `open`; manager gets all three; owner has everything. All
routes are place-aware, so a place manager works only at their own place.

**The report** (`expected_cash = opening float + cash received - cash refunded + pay-ins -
pay-outs`) is added up from the bills, payments and returns at that place inside the session's
time window, so there is no second set of numbers to drift. Closing freezes it
(`till_sessions.report`), with the counted cash and the variance, so a later edit cannot rewrite the day.

**Money on orders** (advances, instalments, balances: `POST /orders/{id}/payments`) is part of cash
received too. Each payment records the place that took it (`location_id`, optional in the request;
the Shop by default, as for a bill). Making the bill later adds no second payment. The bill
itself is sold at a place too (`location_id` on `POST /orders/{id}/invoice`, default the Shop), so
it counts in that till's sales, a cash refund on it comes out of the drawer, and its stock comes
off, and goes back on a return or cancel, at that place.

**Not done / known limits**
- **Requiring a till** is a per-place switch (`plant_units.require_till`, off by default, needs
  `has_till`). When on, `POST /sales/` for an in-store bill there is refused with 409 until a shift
  is open. Online orders, a resent bill (same `client_id`) and offline-synced sales are never
  blocked: offline counters cannot ask the server, and their takings fall into whichever shift
  covers the time they were rung.
- A payment taken in an earlier session and voided now is not netted against this one; a bill or
  order cancelled after its cash was taken is only flagged (`cancelled_with_payments`). The
  manager enters the refund as a cash pay-out.
- Order payments recorded before the place was kept, website payments, and an advance sent only
  as `advance_paid` when an order is created (no payment record) are in no till. A cash order
  payment is not blocked at a place that requires an open till.
- A bill made from an order before it recorded a place is in no till: its sales and any cash
  refund on it are missing from the report.
- One till per place. Two cashiers at one counter share the session; a second till needs a
  `till` row per place.
- Tender types other than cash are totalled but not counted at close (no drawer for UPI).
