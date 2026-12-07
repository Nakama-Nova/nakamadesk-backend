# IGST on sales to another state

Approved by the owner on 2026-12-07. Before this, every bill split GST into CGST and SGST, including a
sale to another state, and the GST summary always reported IGST as zero.

## Which tax a bill gets
- A bill records the state the goods go to. It is prefilled from the customer's GSTIN, else the
  shop's own state, and the cashier can change it at the counter.
- That state differs from the shop's (first two digits of the shop GSTIN): the whole tax is IGST.
  Otherwise CGST and SGST as now. No shop GSTIN: as now.
- To confirm with the accountant: a registered buyer from another state who collects the goods at
  the shop. The prefill charges IGST; the cashier can set the shop's state instead.

## What changes
- Backend: `sales.place_of_supply`; `igst_amount` on sale lines and return lines. One shared
  split, used by counter, timber, recovered-goods and order bills. Returns reverse the same tax
  the bill charged.
- Invoice and credit note PDFs show an IGST column instead of CGST and SGST.
- GST summary and the Excel export report IGST from the lines.
- E-way bill: figures and upload file carry IGST, and the file is allowed for another state.
  A destination that disagrees with the bill's tax is refused.
- Desktop: state choice at the counter; IGST on the counter totals, receipt and bill details.
- Phone: totals preview shows IGST; the server decides the tax either way.

## Unchanged
- Bills already saved are not rewritten. Past inter-state bills are for the accountant to correct.
- The books keep one "GST payable" account.
- Purchases (input tax) and recovered items marked sold outside a bill are not covered.
- Website and phone-made bills with no state chosen follow the customer's GSTIN.
