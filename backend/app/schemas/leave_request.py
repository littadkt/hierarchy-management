from datetime import datetime
from typing import Optional
import uuid
from pydantic import BaseModel, ConfigDict, Field

from app.schemas.user import UserBrief


class LeaveRequestCreate(BaseModel):
    leave_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$", description="Leave date in YYYY-MM-DD format")
    description: str = Field(..., min_length=1, max_length=500, description="Reason / description for leave")
    is_paid_leave: bool = Field(False, description="Whether requesting paid leave")


class LeaveRequestDecision(BaseModel):
    reason: Optional[str] = Field(None, max_length=255, description="Optional rejection reason")


class LeaveRequestOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    leave_date: str
    description: str
    is_paid_leave: bool = False
    status: str = "PENDING"
    reviewed_by_id: Optional[uuid.UUID] = None
    reviewed_at: Optional[datetime] = None
    rejection_reason: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    user: Optional[UserBrief] = None
    reviewed_by: Optional[UserBrief] = None

    model_config = ConfigDict(from_attributes=True)
