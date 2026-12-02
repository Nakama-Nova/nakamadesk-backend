# Statutory pay (slice 1: PF, ESI, professional tax)

> **PF wage ceiling:** 15,000 until September 2026, 25,000 from October 2026 (S.O. 5109(E),
> effective 17 September 2026). The split month of September 2026 is not prorated.

Works out a month's pay from a person's **salary structure** and the days they were paid, with
PF, ESI and professional tax taken out. It only calculates: nothing is paid or posted.

**Confirm with your accountant before using it for real pay.** The migration seeds the figures
usually quoted for these laws; the labour codes are being phased in and states change their
professional tax. A rate is a row with `from_date` (and optionally `to_date`) in
`statutory_rates` / `pt_slabs`, never an edit, so a change is one new row and an old month still
recomputes with the rate it used.

| Seeded | Value |
|---|---|
| PF employee / employer | 12% / 12% of PF wage (basic + DA), PF wage ceiling 15,000 |
| PF pension (EPS) | 8.33% of the capped wage; EPF is the rest of the employer's 12% |
| EDLI / admin | 0.5% / 0.5% |
| ESI employee / employer | 0.75% / 3.25% of gross; applies when full-month gross is up to 21,000 |
| Karnataka professional tax | 0 below 25,000; 200 a month from 25,000, 300 in February |

Rounding: PF to the nearest rupee, ESI always up. Days paid = present 1, half-day 0.5, paid
leave 1, over the month's calendar days (give `paid_days` to override, for example 26-day months).
Every component is prorated by paid days.

| Route | Needs | What |
|---|---|---|
| `PUT /statutory/structure/{user}` | `statutory:structure:write` | Basic, DA, HRA, other, PF and ESI switches, PT state; a new row from a date (default today) |
| `GET /statutory/structure/{user}` | `statutory:payroll:read` | History, newest first |
| `GET /statutory/preview?user_id=&month=2026-11&paid_days=` | read | Gross, PF split (employee, EPS, EPF, EDLI, admin), ESI, professional tax, net pay, employer cost. The structure in force at month end is used |
| `GET /statutory/rates` | read | The rates in force today |

Manager and owner only (paymaster territory). Migration `c1e2f3a4b5d7`.

**Not built yet**
- Income tax (TDS on salary, Form 24Q, Form 16), gratuity, bonus, overtime wages, leave encashment.
- The ECR file for the PF portal, the ESIC contribution file, Form 11 / 2 / F, the statutory registers.
- Posting a month's result into the payroll pay-outs and the ledger (this only previews).
- Rates for other states' professional tax; a screen to edit rates (add a row in the database for now).
- The desktop screens.
