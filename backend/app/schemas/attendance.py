from datetime import datetime
from typing import List, Optional
import uuid
from pydantic import BaseModel, ConfigDict, Field

from app.schemas.user import UserBrief
from app.schemas.schedule import BufferStatusOut


class CheckInRequest(BaseModel):
    note: Optional[str] = Field(None, max_length=255, description="Optional check-in note or work location")
    latitude: Optional[float] = Field(None, description="GPS Latitude captured at check-in")
    longitude: Optional[float] = Field(None, description="GPS Longitude captured at check-in")
    accuracy: Optional[float] = Field(None, description="GPS accuracy in meters")
    wifi_ssid: Optional[str] = Field(None, max_length=100, description="Connected Wi-Fi SSID name (if available from native client)")
    client_ip: Optional[str] = Field(None, max_length=100, description="Deprecated; ignored server-side for network security")
    is_mock_location: Optional[bool] = Field(False, description="Client-detected mock/spoofed location flag")
    mock_reason: Optional[str] = Field(None, max_length=255, description="Reason if mock location was detected")
    altitude: Optional[float] = Field(None, description="GPS altitude")
    speed: Optional[float] = Field(None, description="GPS speed in m/s")


class CheckOutRequest(BaseModel):
    note: Optional[str] = Field(None, max_length=255, description="Optional check-out summary or note")
    latitude: Optional[float] = Field(None, description="GPS Latitude captured at check-out")
    longitude: Optional[float] = Field(None, description="GPS Longitude captured at check-out")
    accuracy: Optional[float] = Field(None, description="GPS accuracy in meters at check-out")
    wifi_ssid: Optional[str] = Field(None, max_length=100, description="Connected Wi-Fi SSID name at check-out")
    client_ip: Optional[str] = Field(None, max_length=100, description="Deprecated; ignored server-side for network security")


class CheckInApprovalDecision(BaseModel):
    reason: Optional[str] = Field(None, max_length=255, description="Optional explanation or rejection reason")


class AttendanceOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    date: str
    check_in_time: Optional[datetime] = None
    check_out_time: Optional[datetime] = None
    total_hours: float = 0.0
    status: str
    is_buffer_used: bool = False
    is_late: bool = False
    late_minutes: int = 0
    schedule_check_in: Optional[str] = None
    schedule_check_out: Optional[str] = None
    check_in_note: Optional[str] = None
    check_out_note: Optional[str] = None
    ip_address: Optional[str] = None
    approval_status: str = "APPROVED"
    requires_approval: bool = False
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    accuracy: Optional[float] = None
    wifi_ssid: Optional[str] = None
    checkout_requires_approval: bool = False
    check_out_ip_address: Optional[str] = None
    check_out_latitude: Optional[float] = None
    check_out_longitude: Optional[float] = None
    check_out_accuracy: Optional[float] = None
    check_out_wifi_ssid: Optional[str] = None
    overtime_status: str = "NONE"
    overtime_hours: float = 0.0
    early_overtime_hours: float = 0.0
    overtime_requested_at: Optional[datetime] = None
    overtime_approved_by_id: Optional[uuid.UUID] = None
    overtime_approved_at: Optional[datetime] = None
    overtime_rejection_reason: Optional[str] = None
    approved_by_id: Optional[uuid.UUID] = None
    approved_at: Optional[datetime] = None
    rejection_reason: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    user: Optional[UserBrief] = None
    approved_by: Optional[UserBrief] = None

    model_config = ConfigDict(from_attributes=True)


class AttendanceTodayStatus(BaseModel):
    is_checked_in: bool
    is_checked_out: bool
    record: Optional[AttendanceOut] = None
    worked_seconds: int = 0
    buffer_status: Optional[BufferStatusOut] = None
    scheduled_check_in: Optional[str] = None
    scheduled_check_out: Optional[str] = None


class AttendanceReportSummary(BaseModel):
    total_records: int = 0
    total_hours: float = 0.0
    average_hours_per_day: float = 0.0
    currently_checked_in: int = 0
    present_count: int = 0
    half_day_count: int = 0


class AttendanceReportResponse(BaseModel):
    items: List[AttendanceOut]
    total: int
    skip: int
    limit: int
    summary: AttendanceReportSummary


class CheckinQrOut(BaseModel):
    id: uuid.UUID
    branch_name: Optional[str] = None
    qr_mode: str = "DAILY"
    token: str
    active_date: Optional[str] = None
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CheckinQrModeUpdate(BaseModel):
    qr_mode: str = Field(..., pattern=r"^(DAILY|PERMANENT)$", description="DAILY or PERMANENT")
    branch_name: Optional[str] = None


class CheckinQrRegenerateRequest(BaseModel):
    branch_name: Optional[str] = None


class QrCheckInRequest(BaseModel):
    qr_token: str = Field(..., min_length=1, max_length=512)
    note: Optional[str] = Field(None, max_length=255)
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    accuracy: Optional[float] = None
    is_mock_location: Optional[bool] = False
    mock_reason: Optional[str] = Field(None, max_length=255)
    altitude: Optional[float] = None
    speed: Optional[float] = None
