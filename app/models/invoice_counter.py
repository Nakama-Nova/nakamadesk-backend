from sqlalchemy import Column, Integer

from app.db.base import Base


class InvoiceCounter(Base):
    """
    One row per calendar year holding the last bill number issued.

    Bill numbers must be consecutive (a GST requirement once registered), so
    they come from this counter, not from random suffixes. See
    invoice_service.generate_invoice_number.
    """

    __tablename__ = "invoice_counters"

    year = Column(Integer, primary_key=True, autoincrement=False)
    last_no = Column(Integer, nullable=False, default=0)


class OrderCounter(Base):
    """Last order number per calendar year. See order_service._generate_order_number."""

    __tablename__ = "order_counters"

    year = Column(Integer, primary_key=True, autoincrement=False)
    last_no = Column(Integer, nullable=False)


class CreditNoteCounter(Base):
    """Last credit note number per Indian financial year (key = the year it starts in)."""

    __tablename__ = "credit_note_counters"

    fy_start = Column(Integer, primary_key=True, autoincrement=False)
    last_no = Column(Integer, nullable=False, default=0)
