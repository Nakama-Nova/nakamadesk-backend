"""Shared by the staff item schemas and the public website schemas."""

from typing import Annotated

from pydantic import BaseModel, StringConstraints


class Spec(BaseModel):
    """One row of a product's information table, e.g. Finish: Natural matte."""

    label: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)
    ]
    value: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
