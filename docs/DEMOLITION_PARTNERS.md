# Partners in a demolition building

One building can be shared with partners, each at a fixed percentage. All money passes
through us: costs and sales are recorded on the building as before.

| Route | Who (`demolition:*`) | What |
|---|---|---|
| `GET /demolition/buildings/{id}/partners` | building read | Result, each share, money in and out, who owes whom |
| `POST /demolition/buildings/{id}/partners`, `PUT /demolition/partners/{id}` | money write | Add or correct a partner and share |
| `DELETE /demolition/partners/{id}` | money write | Only with no money recorded |
| `POST /demolition/partners/{id}/money` | money write | `in` (they gave us) or `out` (we gave them) |
| `POST /demolition/partner-money/{id}/void` | money write | Undo a wrong entry |

- `share` is the partner's percentage of the building's money result so far.
- `balance` = put in − taken out + share. Above zero we owe them; below zero they owe us.
- In the ledger, partner money is held in account 2500 "Partners' money". It is neither
  income nor cost.
- Not done yet: taking the partners' share out of the overall profit report and the ledger's
  profit and loss. Those show the building's whole result; only this view shows our part.
