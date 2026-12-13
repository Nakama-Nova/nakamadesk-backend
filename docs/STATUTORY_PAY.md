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

**Several states.** PF and ESI are central, so they are the same everywhere. Professional tax is
state law, and a person's structure names the state. Each place also carries a `state`
(Andhra Pradesh, Tamil Nadu, Karnataka...), which the desktop uses to pre-select the state for staff
who work there. Seeded (confirm with the accountant, the states revise them):

| State | Professional tax |
|---|---|
| Andhra Pradesh | monthly: nil up to 15,000; 150 up to 20,000; 200 above |
| Karnataka | monthly: nil below 25,000; 200 from 25,000, 300 in February |
| Tamil Nadu | **half-yearly** (Greater Chennai, from the second half of 2024-25), deducted from August and January pay: nil to 21,000; 180 to 30,000; 425 to 45,000; 930 to 60,000; 1,025 to 75,000; 1,250 above |

Tamil Nadu's tax is on six months' pay but a preview sees one month, so in August and January the
slab is matched on this month's pay times six and the result says `pt_estimated`. The month-end
payroll that sees all six months will replace the estimate. `GET /statutory/pt-states` lists the
states that have slabs. A new state is rows in `pt_slabs` (no code change).

Also state-wise, not built yet: minimum wages, the Labour Welfare Fund, and shops and establishments
registers and leave rules.

Rounding: PF to the nearest rupee, ESI always up. Days paid = present 1, half-day 0.5, paid
leave 1, over the month's calendar days (give `paid_days` to override, for example 26-day months).
Every component is prorated by paid days.

| Route | Needs | What |
|---|---|---|
| `PUT /statutory/structure/{user}` | `statutory:structure:write` | Basic, DA, HRA, other, PF and ESI switches, PT state; a new row from a date (default today) |
| `GET /statutory/structure/{user}` | `statutory:payroll:read` | History, newest first |
| `GET /statutory/preview?user_id=&month=2026-11&paid_days=` | read | Gross, PF split (employee, EPS, EPF, EDLI, admin), ESI, professional tax, net pay, employer cost. The structure in force at month end is used |
| `GET /statutory/rates` | read | The rates in force today |

Manager and owner only (paymaster territory). Migrations `c1e2f3a4b5d7` and `d2f3a4b5c6e8` (states).

## Monthly upload files
`GET /statutory/files?month=2026-11` says what the two files will hold and who is left out
(no ESI number, no UAN, no days marked). `/statutory/files/esi` is the ESIC contribution sheet
(CSV; copy the rows into the portal's `.xls` template) and `/statutory/files/pf` the EPFO ECR
text file. Nothing is sent anywhere. Check the first month's files with the accountant.

**Not built yet**
- Income tax (TDS on salary, Form 24Q, Form 16), gratuity, bonus, overtime wages, leave encashment.
- Form 11 / 2 / F (the joining sheet letter only gathers the figures), the statutory registers.
- ESI carrying on to the end of the contribution period (April to September, October to March)
  when a raise takes someone over the wage limit part-way.
- No pension (EPS) share for members past 58.
- Posting a month's result into the payroll pay-outs and the ledger (this only previews).
- Professional tax for states beyond these three.

## Changing a rate or a slab table

The owner (`statutory:rates:write`) can enter new figures without a release:

- `PUT /statutory/rates` `{"from_date": "2027-04-01", "rates": {"pf.wage_ceiling": 25000}}`
- `GET /statutory/pt-slabs?state=Tamil Nadu` and `PUT /statutory/pt-slabs` with a state's whole
  table: `from_date`, `period_months` (1 or 6), `collect_months`, `slabs`.

New figures start on the 1st of a month; earlier months keep the old ones. Saving again with the
same date corrects that entry. Every change is in the audit log.
