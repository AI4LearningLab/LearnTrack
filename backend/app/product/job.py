"""Product-only explicit execution queue; no held-out or merely planned run is auto-started."""
import uuid
from datetime import datetime
from sqlalchemy import DateTime, ForeignKey, String, Text, func, CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.models import Base

class ProductJob(Base):
    __tablename__ = 'product_jobs'
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('experiment_runs.id'), primary_key=True)
    status: Mapped[str] = mapped_column(String(16))
    error: Mapped[str | None] = mapped_column(Text)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),server_default=func.now())
    __table_args__ = (CheckConstraint("status IN ('QUEUED','RUNNING','DONE','FAILED','CANCELLED','CANCEL_REQUESTED')", name='status'),)
