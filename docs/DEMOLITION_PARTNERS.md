# Partners in a demolition building

All money passes through us: costs and sales are recorded on the building as before. Each
person's money counts in one of three ways (`kind`):

| `kind` | Their part of profit or loss | What we owe them |
|---|---|---|
| `percent` | A fixed percentage | money in − money out + share |
| `invested` | In proportion to what each put in, ours included | money in − money out + share |
| `debt` | None | money in − money out |

- One building's sharing partners are either all `percent` or all `invested`. Lenders
  (`debt`) can sit beside either.
- For `invested`, record our own money too (`.../our-money`). The proportion counts money put
  in only: money taken out does not shrink anyone's share.
- No interest is worked out on a `debt`. Do not also enter it on the Loans screen: it would
  be counted twice.

| Route | Who (`demolition:*`) | What |
|---|---|---|
| `GET /demolition/buildings/{id}/partners` | building read | Result, each share, money in and out, who owes whom |
| `POST /demolition/buildings/{id}/partners`, `PUT /demolition/partners/{id}` | money write | Add or correct a partner |
| `DELETE /demolition/partners/{id}` | money write | Only with no money recorded |
| `POST /demolition/partners/{id}/money` | money write | `in` (they gave us) or `out` (we gave them) |
| `POST /demolition/buildings/{id}/our-money` | money write | What we put in (`in`) or took back (`out`) |
| `POST /demolition/partner-money/{id}/void` | money write | Undo a wrong entry |

- `balance` above zero: we owe them; below zero: they owe us.
- Ledger: sharing partners' money is account 2500 "Partners' money"; a debt is 2400 "Loans to
  repay". Neither is income or cost. Our own money here is only a record and is not posted.
- The profit report (`GET /reports/profit`) still counts each building's whole result, and
  says beside it how much of that is the partners' (`partners_share`, all time).
- The books take it out too: the all-time profit and loss shows "Partners' share of demolition
  profit" as a cost, and today's balance sheet shows it as money owed. A chosen month or a past
  day still shows the whole result, because shares are not worked out per date.
