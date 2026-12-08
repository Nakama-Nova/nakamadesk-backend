# Estimates: timber, furniture, carvings and demolition

2026-12-08. The owner asked for the design to be decided from what the system already does.

## What it is for
Work out a price for a walk-in enquiry, keep the working private, print a quotation, and turn an
accepted estimate into the order or demolition building without typing it again.

## Approaches
1. **One `estimates` record with cost lines for all four kinds (chosen).** One list, one set of
   rights, and it reuses the timber rate list, the quotation letter, orders and demolition.
2. Extend the quotation letter. It is a frozen paper, so it cannot hold private costs.
3. A separate calculator per business. Four times the code for the same adding up.

## Rules
- Kinds: `timber`, `furniture`, `carving`, `demolition`. Status: `open`, `accepted`, `rejected`.
- A line is section, description, quantity, unit, rate. A timber line may name species, grade and
  form instead of a rate; the rate list fills it in and the estimate keeps that rate.
- Furniture and carving: lines are costs. Price = cost + profit %, one quotation row per `piece`.
- Timber: lines are selling rates from the list, one quotation row each.
- Demolition: `recovered` lines are what the material will fetch (R), the rest are costs (C).
  If R >= C x (1 + profit%), we can pay up to R / (1 + profit%) - C. Otherwise they should pay
  us C x (1 + profit%) - R.
- A typed `quoted_amount` (before GST) replaces the worked-out figure.
- GST % is per estimate and 0 unless set; never added when we are the ones paying.
- The quotation shows prices only, never costs or profit.
- Accepting: furniture and carving make a custom order (draft); demolition makes the building,
  or wins one still `quoting`; timber is only marked, and billed at the counter as before.
- Rights `sales:estimate:read|write`: owner and manager.
- `order_items.gst_percent` is new, so a bill made from an estimate shows the GST that was quoted.
  Other custom pieces stay at 0, as before.

## Not included
Desktop and phone screens (separate repositories), photos or drawings on an estimate, saved
labour or carving rates, an estimate the website customer can ask for.
