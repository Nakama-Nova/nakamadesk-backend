# Timber price list, e-way bill and forest register

Approved by the owner on 2026-12-07. States to cover: the southern states, Maharashtra and Odisha.
Built in three steps, in this order; each is useful on its own.

## 1. Price list
- A rate before GST per species, grade, kind (log or sawn) and unit (cft, running foot, piece, kg).
  A rate with no grade applies to every grade that has none of its own.
- Whoever may edit species and grades edits rates; whoever may see the depot sees and prints them.
- The counter bill fills the rate in; the cashier may change it. A saved bill keeps its own rate.
- Not included: size bands, dated price history, customer-wise rates.

## 2. E-way bill
- Warn when a timber bill needs one: above Rs 50,000 between states and within Karnataka, Kerala,
  Andhra Pradesh, Telangana and Odisha; above Rs 1,00,000 within Maharashtra and Tamil Nadu.
  The limits must be settings, to be confirmed with the accountant.
- Take vehicle and distance, make the upload file for ewaybillgst.gov.in, keep the number.
- Not included: generating it directly through the government API.

## 3. Forest register
- One common register by date and lot: logs received (with permit), logs sawn, planks produced,
  timber sent out. PDF with the yard's licence number.
- A state's exact columns are matched when its blank form is in hand. Confirmed so far: Odisha
  keeps round wood and sawn timber in Forms D and E; Andhra's 1969 rules name Form III (A) and (B).
- Not included: transit permits (the portal or forest office issues them; we keep the number).
