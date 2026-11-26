import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, List, Optional
from sqlalchemy import Boolean, DateTime, Float, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.user import User


class SalarySchedule(Base):
    __tablename__ = "salary_schedules"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(
        String(100), unique=True, index=True, nullable=False, comment="Schedule name (e.g. Standard 10K/26d/9h)"
    )
    monthly_basic_salary: Mapped[float] = mapped_column(
        Float, default=10000.0, nullable=False, comment="Monthly basic salary in currency"
    )
    monthly_working_days: Mapped[float] = mapped_column(
        Float, default=26.0, nullable=False, comment="Monthly standard working days (e.g. 26)"
    )
    daily_working_hours: Mapped[float] = mapped_column(
        Float, default=9.0, nullable=False, comment="Standard daily working hours (e.g. 9 hrs)"
    )
    overtime_rate_multiplier: Mapped[float] = mapped_column(
        Float, default=1.25, nullable=False, comment="Overtime rate multiplier (e.g. 1.25x)"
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

    # Relationships
    users: Mapped[List["User"]] = relationship(
        "User",
        foreign_keys="User.salary_schedule_id",
        lazy="selectin",
        viewonly=True,
    )

    @property
    def per_day_salary(self) -> float:
        """per day working salary = monthly_basic_salary / monthly_working_days"""
        if self.monthly_working_days and self.monthly_working_days > 0:
            return round(self.monthly_basic_salary / self.monthly_working_days, 2)
        return 0.0

    @property
    def per_hour_salary(self) -> float:
        """per hour working salary = per_day_working_salary / daily_working_hours"""
        if self.daily_working_hours and self.daily_working_hours > 0:
            return round(self.per_day_salary / self.daily_working_hours, 2)
        return 0.0

    @property
    def overtime_hourly_salary(self) -> float:
        """overtime working salary = overtime_hourly_rate * per_hour_working_salary"""
        return round(self.overtime_rate_multiplier * self.per_hour_salary, 2)
