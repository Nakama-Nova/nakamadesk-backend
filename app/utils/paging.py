"""Optional paging for lists that can grow. With nothing asked for, a list comes back as it
always did, so older desktop and phone versions see no change."""

from typing import Optional

from fastapi import Query


class Page:
    def __init__(
        self,
        limit: Optional[int] = Query(None, ge=1, le=500),
        offset: int = Query(0, ge=0),
    ):
        self.limit, self.offset = limit, offset

    def apply(self, query):
        """On a query that is already ordered."""
        if self.offset:
            query = query.offset(self.offset)
        if self.limit:
            query = query.limit(self.limit)
        return query

    def cut(self, rows: list) -> list:
        end = self.offset + self.limit if self.limit else None
        return rows[self.offset : end]
