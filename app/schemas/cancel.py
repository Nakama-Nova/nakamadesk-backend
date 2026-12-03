from pydantic import BaseModel, Field


class CancelRequest(BaseModel):
    """Why something is being cancelled; kept on the record."""

    reason: str = Field(min_length=3, max_length=200)
