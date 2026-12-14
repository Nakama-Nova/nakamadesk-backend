# Money borrowed

Loans from relatives and friends, against gold, from a bank or a financier
(`source`: `relative`, `friend`, `gold`, `bank`, `finance`, `other`).

| Route | Who | What |
|---|---|---|
| `POST /finance/loans/quote` | ledger readers | What a loan would cost over `months`. Saves nothing |
| `POST /finance/loans` | owner | Record money borrowed |
| `GET /finance/loans?as_of=` | ledger readers | Each loan: principal owed, interest paid, interest due on that day |
| `POST /finance/loans/{id}/repayments` | owner | Pay back `principal`, `interest` or both |
| `PUT /finance/loans/{id}` | owner | Correct a loan typed wrong; payments already made stay |
| `POST /finance/loans/{id}/uses` | owner | Say where part of the loan went: `area`, `amount`, `used_on`, `note` |
| `POST /finance/loans/{id}/void`, `/repayments/{id}/void`, `/uses/{id}/void` | owner | Undo a wrong entry (kept on record) |

## Where the money went

`area` is `demolition`, `timber`, `carving` (wood carving, arts and crafts), `furniture`
(furniture and shop) or `other`. One loan can be split over several. Each loan answers with
`used`, `unused`, `used_by_area` and the `uses` themselves; together they cannot be more than
the loan. A use is only a note: it posts nothing to the ledger and writes no expense, so keep
recording purchases and expenses as before.

## Interest

| Field | Meaning |
|---|---|
| `interest_type` | `none`, `simple`, `compound` |
| `rate` with `rate_basis` = `per_100_month` | Rupees per 100 a month. 2 means 24 percent a year |
| `rate` with `rate_basis` = `percent_year` | Percent a year |
| `compound_every` | 1, 3, 6 or 12 months (12 by default) |
| `months` | How long it is expected to be held: gives `due_on`, `interest_for_term`, `total_for_term` |
| `gold_grams`, `reference` | What was pledged and the receipt number |

Time is whole calendar months from the day the money was taken; days over count as thirtieths
of a month. Simple interest runs on the principal still owed. Compound interest adds unpaid
interest to the loan every `compound_every` months; money paid on that day counts first.
`interest_due` below zero means interest was paid in advance. Lenders and banks count in their
own ways (by the day, minimum periods, charges), so their slip is the final figure.

## In the books

Borrowed money is not income and paying principal back is not a cost. The ledger holds it in
"Loans to repay" (2400). Interest paid is written as an expense ("Loan interest"), so profit
and the accounts follow; do not enter it again under Expenses. Interest that is due but not
yet paid is shown on the loan only, not in profit or the ledger.

Not yet: a screen in the apps, reminders before a loan falls due, auctions or release of
pledged gold.
