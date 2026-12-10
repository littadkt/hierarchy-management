import uuid
from datetime import datetime, timezone
from typing import Optional
from sqlalchemy import Boolean, DateTime, Float, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WagesSchedule(Base):
    __tablename__ = "wages_schedules"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(
        String(100), unique=True, index=True, nullable=False
    )
    daily_wage: Mapped[float] = mapped_column(
        Float, default=500.0, nullable=False
    )
    daily_working_hours: Mapped[float] = mapped_column(
        Float, default=9.0, nullable=False
    )
    overtime_rate_multiplier: Mapped[float] = mapped_column(
        Float, default=1.25, nullable=False
    )
    description: Mapped[Optional[str]] = mapped_column(
        String(255), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    @property
    def per_hour_wage(self) -> float:
        if self.daily_working_hours and self.daily_working_hours > 0:
            return round(self.daily_wage / self.daily_working_hours, 2)
        return 0.0

    @property
    def overtime_hourly_wage(self) -> float:
        return round(self.overtime_rate_multiplier * self.per_hour_wage, 2)
