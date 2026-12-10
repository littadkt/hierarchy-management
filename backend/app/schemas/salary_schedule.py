import uuid
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field


class SalaryScheduleBase(BaseModel):
    name: str = Field(..., min_length=2, max_length=100, description="Name of salary schedule")
    monthly_basic_salary: float = Field(..., gt=0, description="Monthly basic salary (e.g. 10000)")
    monthly_working_days: float = Field(26.0, gt=0, le=31, description="Standard monthly working days (e.g. 26)")
    daily_working_hours: float = Field(9.0, gt=0, le=24, description="Standard daily working hours (e.g. 9.0)")
    overtime_rate_multiplier: float = Field(1.25, gt=0, description="Overtime hourly multiplier (e.g. 1.25 for 1.25x)")
    description: Optional[str] = Field(None, max_length=255)
    is_active: bool = True


class SalaryScheduleCreate(SalaryScheduleBase):
    pass


class SalaryScheduleUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=100)
    monthly_basic_salary: Optional[float] = Field(None, gt=0)
    monthly_working_days: Optional[float] = Field(None, gt=0, le=31)
    daily_working_hours: Optional[float] = Field(None, gt=0, le=24)
    overtime_rate_multiplier: Optional[float] = Field(None, gt=0)
    description: Optional[str] = None
    is_active: Optional[bool] = None


class SalaryScheduleOut(SalaryScheduleBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    per_day_salary: float
    per_hour_salary: float
    overtime_hourly_salary: float
    assigned_users_count: Optional[int] = 0
    created_at: datetime
    updated_at: datetime


class UserSalaryAssignment(BaseModel):
    salary_schedule_id: Optional[uuid.UUID] = None


class SalaryCalculationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID
    full_name: str
    email: str
    role: str
    branch: Optional[str] = None
    department: Optional[str] = None
    salary_schedule_id: Optional[uuid.UUID] = None
    salary_schedule_name: Optional[str] = None
    month: str  # YYYY-MM
    has_salary_schedule: bool = True

    # Rate parameters
    monthly_basic_salary: float = 0.0
    monthly_working_days: float = 0.0
    daily_working_hours: float = 0.0
    overtime_rate_multiplier: float = 1.0
    per_day_salary: float = 0.0
    per_hour_salary: float = 0.0
    overtime_hourly_salary: float = 0.0

    # Monthly attendance summary
    present_days: float = 0.0
    half_days: float = 0.0
    leave_days: float = 0.0
    paid_leave_days: float = 0.0
    effective_working_days: float = 0.0
    total_hours_worked: float = 0.0
    total_overtime_hours: float = 0.0

    # Monetary calculations
    half_day_deduction: float = 0.0
    leave_deduction: float = 0.0
    earned_basic_salary: float = 0.0
    overtime_pay: float = 0.0
    net_salary: float = 0.0
