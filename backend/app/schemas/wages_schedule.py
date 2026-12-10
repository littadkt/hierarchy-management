from datetime import datetime
from typing import Optional
import uuid
from pydantic import BaseModel, ConfigDict, Field


class WagesScheduleCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    daily_wage: float = Field(..., gt=0)
    daily_working_hours: float = Field(9.0, gt=0, le=24)
    overtime_rate_multiplier: float = Field(1.25, ge=0)
    description: Optional[str] = Field(None, max_length=255)


class WagesScheduleUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    daily_wage: Optional[float] = Field(None, gt=0)
    daily_working_hours: Optional[float] = Field(None, gt=0, le=24)
    overtime_rate_multiplier: Optional[float] = Field(None, ge=0)
    description: Optional[str] = Field(None, max_length=255)
    is_active: Optional[bool] = None


class WagesScheduleOut(BaseModel):
    id: uuid.UUID
    name: str
    daily_wage: float
    daily_working_hours: float
    overtime_rate_multiplier: float
    per_hour_wage: float
    overtime_hourly_wage: float
    description: Optional[str] = None
    is_active: bool = True
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
