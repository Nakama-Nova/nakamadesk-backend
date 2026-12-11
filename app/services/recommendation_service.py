"""
What to show a shopper next. Plain counting over what the shop has sold plus how
alike two pieces are; nothing is tracked about the person.

A piece scores for being bought with something they saw or bought (the strongest
sign), then for the same category, wood and kind. With nothing to go on, the
best sellers are shown.
"""

from collections import Counter
from typing import List

from sqlalchemy import func

from app.models.item import Item
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.sale_item import SaleItem
from app.repositories.base import AbstractUnitOfWork
from app.schemas.public import PublicProduct
from app.services import public_service

TOGETHER = 4  # per time it was bought alongside, counted up to TOGETHER_CAP
TOGETHER_CAP = 3


def _bought_with(db, seed_ids) -> Counter:
    """item id -> how many orders and bills held it together with a seed."""
    found: Counter = Counter()
    for line, parent in ((OrderItem, OrderItem.order_id), (SaleItem, SaleItem.sale_id)):
        together = db.query(parent).filter(line.item_id.in_(seed_ids))
        query = db.query(line.item_id, func.count(func.distinct(parent))).filter(
            parent.in_(together), line.item_id.isnot(None)
        )
        if line is OrderItem:
            query = query.join(Order, Order.id == OrderItem.order_id).filter(
                Order.status != "cancelled"
            )
        for item_id, times in query.group_by(line.item_id):
            found[item_id] += times
    return found


def _sold(db) -> Counter:
    found: Counter = Counter()
    for line in (OrderItem, SaleItem):
        query = db.query(line.item_id, func.sum(line.quantity)).filter(
            line.item_id.isnot(None)
        )
        for item_id, units in query.group_by(line.item_id):
            found[item_id] += units or 0
    return found


def _alike(a: Item, b: Item) -> int:
    def same(x, y):
        return bool(x) and str(x).strip().lower() == str(y or "").strip().lower()

    return (
        (2 if a.category_id and a.category_id == b.category_id else 0)
        + (1 if same(a.wood_type, b.wood_type) else 0)
        + (1 if same(a.item_type, b.item_type) else 0)
    )


def recommend(
    uow: AbstractUnitOfWork, seed_slugs=(), seed_ids=(), limit: int = 4
) -> List[PublicProduct]:
    """
    Up to `limit` published pieces for someone who saw `seed_slugs` or bought
    `seed_ids`. None of the seeds is offered back.
    """
    db = uow.session
    published = db.query(Item).filter(*public_service._published()).all()
    wanted, bought = set(seed_slugs), set(seed_ids)
    seeds = [i for i in published if i.slug in wanted or i.id in bought]
    if bought - {i.id for i in seeds}:  # bought something since taken off the site
        seeds += db.query(Item).filter(Item.id.in_(bought - {i.id for i in seeds}))
    skip = {i.id for i in seeds}
    together = _bought_with(db, list(skip)) if skip else Counter()
    sold = _sold(db)

    def score(item: Item) -> int:
        alike = max((_alike(item, s) for s in seeds), default=0)
        return TOGETHER * min(together[item.id], TOGETHER_CAP) + alike

    ranked = sorted(
        (i for i in published if i.id not in skip),
        key=lambda i: (-score(i), -sold[i.id], i.name),
    )
    return public_service._products_for(uow, ranked[:limit])
