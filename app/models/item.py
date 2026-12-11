import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship

from app.db.base import Base


class Item(Base):
    """
    SQLAlchemy model for inventory items.

    Stores product details, pricing, stock levels, GST info, and production cost.
    Uses version-based optimistic locking for concurrent stock updates.
    """

    __tablename__ = "items"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    sku = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, index=True, nullable=False)
    description = Column(Text, nullable=True)
    category_id = Column(UUID(as_uuid=True), ForeignKey("categories.id"), nullable=True)
    unit = Column(String, default="pcs")
    purchase_price = Column(Numeric(10, 2), default=0.0)
    selling_price = Column(Numeric(10, 2), default=0.0)
    gst_percent = Column(Numeric(10, 2), default=0.0)
    # set: the selling price follows cost + this profit %; empty: the price is typed by hand
    profit_percent = Column(Numeric(7, 2), nullable=True)
    hsn_code = Column(String, index=True)
    current_stock = Column(Integer, default=0)
    min_stock = Column(Integer, default=5)
    production_cost = Column(Numeric(10, 2), default=0.0)
    image_url = Column(String, nullable=True)

    # --- Public catalogue (website). Staff edit these; shoppers never see costs.
    slug = Column(String, unique=True, index=True, nullable=True)
    is_published = Column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    made_to_order = Column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    lead_time_days = Column(Integer, nullable=True)
    short_desc = Column(
        Text, nullable=True
    )  # shopper-facing; `description` is internal
    wood_type = Column(String, nullable=True)
    dimensions_mm = Column(JSONB, nullable=True)  # {"l":700,"w":650,"h":950}
    highlights = Column(JSONB, nullable=True)  # ["Hand-carved headboard", ...]
    # A list, not an object: JSONB does not keep an object's key order
    specs = Column(JSONB, nullable=True)  # [{"label":"Finish","value":"Matte"}]
    care_instructions = Column(Text, nullable=True)
    warranty = Column(Text, nullable=True)  # empty = the website says nothing

    # --- 3D Lab (staff only; never part of the public API) -----------------
    # furniture, or sculpture (a temple carving). The code (SKU) is generated from it.
    item_type = Column(
        String,
        nullable=False,
        default="furniture",
        server_default="furniture",
        index=True,
    )
    is_furniture = Column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    size_presets = Column(
        JSONB, nullable=True
    )  # {"S": {"l":..,"w":..,"h":..}, "M": .., "L": ..}
    is_active = Column(Boolean, default=True)
    version_id = Column(
        Integer, default=1, server_default="1", nullable=False
    )  # For optimistic locking
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())

    bom_entries = relationship(
        "BillOfMaterials", back_populates="item", cascade="all, delete-orphan"
    )

    __mapper_args__ = {"version_id_col": version_id}
