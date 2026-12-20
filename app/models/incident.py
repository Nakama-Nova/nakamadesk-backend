import uuid

from sqlalchemy import (
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


class SiteIncident(Base):
    """
    One line of the accident register: an injury, a near miss or damage at a place or a
    demolition site. It is never deleted: what was done afterwards is added to the same line
    and it is closed when finished.
    """

    __tablename__ = "site_incidents"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    number = Column(String, unique=True, index=True, nullable=False)
    occurred_on = Column(Date, nullable=False, index=True)
    occurred_time = Column(String)  # "14:30", as told
    kind = Column(String, nullable=False)  # injury, near_miss, property_damage, other
    severity = Column(
        String, nullable=False
    )  # none, first_aid, medical, hospital, fatal
    place_id = Column(
        UUID(as_uuid=True), ForeignKey("plant_units.id", ondelete="SET NULL")
    )
    building_id = Column(
        UUID(as_uuid=True), ForeignKey("demo_buildings.id", ondelete="SET NULL")
    )
    person_name = Column(String)
    person_role = Column(String)  # staff, casual labour, visitor, other
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    casual_worker_id = Column(
        UUID(as_uuid=True), ForeignKey("casual_workers.id", ondelete="SET NULL")
    )
    what_happened = Column(Text, nullable=False)
    injury = Column(Text)
    treatment = Column(Text)
    days_lost = Column(Integer, nullable=False, default=0, server_default="0")
    reported_to = Column(String)  # e.g. ESIC, labour inspector, police
    corrective_action = Column(Text)
    status = Column(String, nullable=False, default="open", server_default="open")
    closed_on = Column(Date)
    recorded_by = Column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
