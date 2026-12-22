from datetime import date
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.finance import projector, reconcile, reports, service
from app.finance.schemas import (
    AccountIn,
    AccountOut,
    AccountUpdate,
    BalanceSheet,
    Closing,
    ClosingIn,
    EditIn,
    EntryOut,
    HistoryOut,
    JournalIn,
    Ledger,
    ProblemOut,
    ProfitAndLoss,
    Reconciliation,
    ReverseIn,
    SyncIn,
    SyncOut,
    TrialBalance,
)
from app.iam.service import require
from app.models.user import User

router = APIRouter(prefix="/finance", tags=["Finance ledger"])

# Who may do what lives in the roles (see app/iam/defaults.py): the accountant reads, never changes.
READ = "finance:ledger:read"
BALANCE_SHEET = "finance:balance_sheet:read"
WRITE = "finance:ledger:write"


@router.get("/accounts", response_model=List[AccountOut])
def list_accounts(
    include_inactive: bool = False,
    _: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    """The chart of accounts."""
    return service.list_accounts(db, include_inactive)


@router.post("/accounts", response_model=AccountOut, status_code=201)
def create_account(
    body: AccountIn,
    current_user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    """Owner only. Add an account; accounts are never deleted, only switched off."""
    return service.create_account(db, body, current_user.id)


@router.patch("/accounts/{code}", response_model=AccountOut)
def update_account(
    code: str,
    body: AccountUpdate,
    current_user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    """Owner only. Rename an account or switch it off (nothing more can be posted to it)."""
    return service.update_account(db, code, body, current_user.id)


@router.get("/trial-balance", response_model=TrialBalance)
def trial_balance(
    as_of: Optional[date] = None,
    _: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    """Every account's totals and balance up to `as_of` (today by default)."""
    return service.trial_balance(db, as_of)


@router.get("/profit-and-loss", response_model=ProfitAndLoss)
def profit_and_loss(
    date_from: Optional[date] = Query(None, alias="from"),
    date_to: Optional[date] = Query(None, alias="to"),
    _: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    """Income minus expenses over a period, from the ledger. Leave the dates out for all time."""
    return reports.profit_and_loss(db, date_from, date_to)


@router.get("/balance-sheet", response_model=BalanceSheet)
def balance_sheet(
    as_of: Optional[date] = None,
    _: User = Depends(require(BALANCE_SHEET)),
    db: Session = Depends(get_db),
):
    """What the business has, owes and is worth on a day (today by default). Owner and accountant."""
    return reports.balance_sheet(db, as_of)


@router.get("/ledger/{code}", response_model=Ledger)
def account_ledger(
    code: str,
    date_from: Optional[date] = Query(None, alias="from"),
    date_to: Optional[date] = Query(None, alias="to"),
    _: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    """One account's entries with a running balance, after an opening balance."""
    return service.ledger(db, code, date_from, date_to)


@router.get("/history", response_model=List[HistoryOut])
def change_history(
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    """Who changed what in the books, newest first."""
    return service.history(db, limit, offset)


@router.get("/entries", response_model=List[EntryOut])
def list_entries(
    date_from: Optional[date] = Query(None, alias="from"),
    date_to: Optional[date] = Query(None, alias="to"),
    kind: Optional[str] = Query(None, pattern="^(manual|posting|reversal)$"),
    source_type: Optional[str] = Query(None, max_length=40),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    return service.list_entries(
        db, date_from, date_to, kind, source_type, limit, offset
    )


@router.get("/entries/{entry_id}", response_model=EntryOut)
def get_entry(
    entry_id: UUID,
    _: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    return service.get_entry(db, entry_id)


@router.post("/journal", response_model=EntryOut, status_code=201)
def post_journal(
    body: JournalIn,
    current_user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    """
    Owner only. A manual entry (opening balances, money the owner puts in or takes out,
    a correction). It must balance and needs a reason; it cannot be dated in the future
    or inside a closed month.
    """
    return service.post_journal(db, body, current_user.id)


@router.put("/entries/{entry_id}", response_model=EntryOut, status_code=201)
def edit_entry(
    entry_id: UUID,
    body: EditIn,
    current_user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    """
    Owner only. Correct an entry you typed in: send the corrected date, memo and lines
    with a reason. The old entry is reversed and the new one posted in one step (the
    ledger is never rewritten); the response is the new entry. An entry that came from a
    sale, expense or other record is corrected at that record instead (409 here).
    """
    return service.edit_entry(db, entry_id, body, current_user.id)


@router.post("/entries/{entry_id}/reverse", response_model=EntryOut, status_code=201)
def reverse_entry(
    entry_id: UUID,
    body: ReverseIn,
    current_user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    """Owner only. Undo an entry by posting its mirror image. The original stays."""
    return service.reverse(db, entry_id, body, current_user.id)


@router.get("/closing", response_model=Closing)
def get_closing(_: User = Depends(require(READ)), db: Session = Depends(get_db)):
    """The date the books are closed through (nothing can be posted on or before it)."""
    return service.get_closing(db)


@router.put("/closing", response_model=Closing)
def set_closing(
    body: ClosingIn,
    current_user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    """Owner only. Close the books through a date, or open them again. Always audited."""
    return service.set_closing(db, body, current_user.id)


@router.post("/sync", response_model=SyncOut)
def sync(
    body: SyncIn,
    current_user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    """
    Owner only. Write the ledger from the sales and order payments recorded in the app.
    Safe to repeat: each record is posted once per version, and a changed record is
    reversed and posted again. Leave the dates out to cover everything.
    """
    result = projector.project(db, current_user.id, body.date_from, body.date_to)
    return _sync_out(result)


def _sync_out(result) -> SyncOut:
    return SyncOut(
        posted=result.posted,
        reversed=result.reversed,
        unchanged=result.unchanged,
        nothing_to_post=result.nothing_to_post,
        problems=[
            ProblemOut(
                source_type=p.source_type,
                source_id=p.source_id,
                code=p.code,
                detail=p.detail,
            )
            for p in result.problems
        ],
    )


@router.get("/reconciliation", response_model=Reconciliation)
def reconciliation(
    date_from: Optional[date] = Query(None, alias="from"),
    date_to: Optional[date] = Query(None, alias="to"),
    _: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    """
    The ledger against the profit report, month by month: sales, and the money customers
    paid on orders. `agrees` is true only when every difference is zero and nothing is
    waiting to be posted.
    """
    return reconcile.reconcile(db, date_from, date_to)


@router.get("/exceptions", response_model=List[ProblemOut])
def exceptions(
    date_from: Optional[date] = Query(None, alias="from"),
    date_to: Optional[date] = Query(None, alias="to"),
    _: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    """Records the ledger cannot post cleanly, and why (a dry run; nothing is written)."""
    result = projector.project(db, date_from=date_from, date_to=date_to, dry_run=True)
    return _sync_out(result).problems


@router.get("/export/trial-balance")
def export_trial_balance_csv(
    as_of: Optional[date] = None,
    _: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    """Auditor CSV export of the trial balance up to `as_of`."""
    import csv
    import io

    from fastapi.responses import Response

    tb = service.trial_balance(db, as_of)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            "Account Code",
            "Account Name",
            "Type",
            "Debit Total",
            "Credit Total",
            "Balance",
        ]
    )
    for row in tb.rows:
        w.writerow(
            [
                row.code,
                row.name,
                row.type,
                f"{row.debit_total:.2f}",
                f"{row.credit_total:.2f}",
                f"{row.balance:.2f}",
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="trial-balance.csv"'},
    )


@router.get("/export/ledger/{code}")
def export_ledger_csv(
    code: str,
    date_from: Optional[date] = Query(None, alias="from"),
    date_to: Optional[date] = Query(None, alias="to"),
    _: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    """Auditor CSV export for one account's ledger."""
    import csv
    import io
    import re

    from fastapi.responses import Response

    led = service.ledger(db, code, date_from, date_to)
    safe_code = re.sub(r"[^A-Za-z0-9_-]", "", code) or "account"
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Memo", "Debit", "Credit", "Running Balance"])
    for row in led.lines:
        w.writerow(
            [
                row.entry_date.isoformat(),
                row.memo,
                f"{row.debit:.2f}",
                f"{row.credit:.2f}",
                f"{row.balance:.2f}",
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="ledger-{safe_code}.csv"'
        },
    )


@router.get("/depreciation/preview")
def depreciation_preview(
    as_of: Optional[date] = Query(None),
    _: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    """Preview straight-line machine depreciation due through `as_of`."""
    return service.preview_depreciation(db, as_of)


@router.post("/depreciation/run", status_code=201)
def depreciation_run(
    as_of: Optional[date] = Query(None),
    current_user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    """Owner only. Post unrecorded machine depreciation (Dr 5300 / Cr 1410) through `as_of`."""
    return service.run_depreciation(db, current_user.id, as_of)
