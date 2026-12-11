from datetime import datetime
from typing import Any, List, Optional
import uuid
from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import Role, User
from app.schemas.attendance import (
    AttendanceOut,
    AttendanceReportResponse,
    AttendanceTodayStatus,
    CheckInApprovalDecision,
    CheckInRequest,
    CheckOutRequest,
    CheckinQrModeUpdate,
    CheckinQrOut,
    CheckinQrRegenerateRequest,
    QrCheckInRequest,
)
from app.schemas.schedule import BufferStatusOut
from app.services.attendance_service import AttendanceService

router = APIRouter()


@router.get("/today", response_model=AttendanceTodayStatus)
async def get_today_status(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Get current user's attendance status and active session duration for today"""
    return await AttendanceService.get_today_status(session, current_user.id)


@router.get("/buffer-status", response_model=BufferStatusOut)
async def get_buffer_status(
    user_id: Optional[uuid.UUID] = Query(None, description="Optional user ID for admin/management lookup"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Get monthly grace buffer days used and remaining for current user or selected user"""
    target_user = current_user
    if user_id and current_user.role in [Role.SUPER_ADMIN, Role.ADMIN]:
        from app.services.user_service import UserService
        u = await UserService.get_by_id(session, user_id)
        if u:
            target_user = u
    return await AttendanceService.get_user_buffer_status(session, target_user)


from app.core.ip_utils import get_client_ip


@router.post("/check-in", response_model=AttendanceOut, status_code=status.HTTP_201_CREATED)
async def check_in(
    request: Request,
    payload: Optional[CheckInRequest] = None,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Record user check-in for today (with Wi-Fi restriction and GPS capture)"""
    # Securely extract client IP from connection/trusted proxy headers (ignoring any client-supplied payload overrides)
    ip_addr = get_client_ip(request)

    note = payload.note if payload else None
    lat = payload.latitude if payload else None
    lng = payload.longitude if payload else None
    acc = payload.accuracy if payload else None
    ssid = payload.wifi_ssid if payload else None
    is_mock = bool(payload.is_mock_location) if payload else False
    mock_reason = payload.mock_reason if payload else None
    speed = payload.speed if payload else None

    return await AttendanceService.check_in(
        session=session,
        user=current_user,
        note=note,
        ip_address=ip_addr,
        latitude=lat,
        longitude=lng,
        accuracy=acc,
        wifi_ssid=ssid,
        is_mock_location=is_mock,
        mock_reason=mock_reason,
        speed=speed,
    )


@router.get("/pending-approvals", response_model=List[AttendanceOut])
async def get_pending_checkin_approvals(
    branch: Optional[str] = Query(None, description="Filter check-in approvals by branch"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """List all check-ins awaiting supervisor approval (off-network check-ins)"""
    return await AttendanceService.list_pending_checkin_approvals(session, current_user, branch)


@router.post("/{id}/approve", response_model=AttendanceOut)
async def approve_checkin(
    id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Approve an off-network check-in request"""
    return await AttendanceService.approve_check_in(session, id, current_user)


@router.post("/{id}/reject", response_model=AttendanceOut)
async def reject_checkin(
    id: uuid.UUID,
    payload: Optional[CheckInApprovalDecision] = None,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Reject an off-network check-in request with optional reason"""
    reason = payload.reason if payload else None
    return await AttendanceService.reject_check_in(session, id, current_user, reason)


@router.get("/pending-overtime", response_model=List[AttendanceOut])
async def get_pending_overtime_approvals(
    branch: Optional[str] = Query(None, description="Filter overtime approvals by branch"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """List all pending overtime / missed-checkout requests (Admins & Super Admins)"""
    return await AttendanceService.list_pending_overtime_approvals(session, current_user, branch)


@router.post("/{id}/overtime/approve", response_model=AttendanceOut)
async def approve_overtime(
    id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Approve an overtime request so hours past scheduled checkout count as overtime"""
    return await AttendanceService.approve_overtime(session, id, current_user)


@router.post("/{id}/overtime/reject", response_model=AttendanceOut)
async def reject_overtime(
    id: uuid.UUID,
    payload: Optional[CheckInApprovalDecision] = None,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Reject an overtime request; marks user checked out on scheduled time with no overtime"""
    reason = payload.reason if payload else None
    return await AttendanceService.reject_overtime(session, id, current_user, reason)


@router.post("/check-out", response_model=AttendanceOut)
async def check_out(
    request: Request,
    payload: Optional[CheckOutRequest] = None,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Record user check-out for today and calculate worked hours"""
    ip_addr = get_client_ip(request)
    note = payload.note if payload else None
    lat = payload.latitude if payload else None
    lng = payload.longitude if payload else None
    acc = payload.accuracy if payload else None
    ssid = payload.wifi_ssid if payload else None
    return await AttendanceService.check_out(
        session=session,
        user=current_user,
        note=note,
        ip_address=ip_addr,
        latitude=lat,
        longitude=lng,
        accuracy=acc,
        wifi_ssid=ssid,
    )


@router.get("/my-history", response_model=AttendanceReportResponse)
async def get_my_attendance_history(
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """View personal attendance log"""
    return await AttendanceService.list_attendance_report(
        session=session,
        current_user=current_user,
        start_date=start_date,
        end_date=end_date,
        user_id=current_user.id,
        skip=skip,
        limit=limit,
    )


@router.get("/report", response_model=AttendanceReportResponse)
async def get_attendance_report(
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    branch_id: Optional[uuid.UUID] = Query(None, description="Filter by Branch"),
    department: Optional[str] = Query(None, description="Filter by Department"),
    user_id: Optional[uuid.UUID] = Query(None, description="Filter by User"),
    status: Optional[str] = Query(None, description="PRESENT, CHECKED_IN, HALF_DAY, LATE"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """View team/organization attendance report (scoped by role hierarchy)"""
    return await AttendanceService.list_attendance_report(
        session=session,
        current_user=current_user,
        start_date=start_date,
        end_date=end_date,
        branch_id=branch_id,
        department=department,
        user_id=user_id,
        status_filter=status,
        skip=skip,
        limit=limit,
    )


@router.get("/export")
async def export_attendance_report(
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    branch_id: Optional[uuid.UUID] = Query(None, description="Filter by Branch"),
    department: Optional[str] = Query(None, description="Filter by Department"),
    user_id: Optional[uuid.UUID] = Query(None, description="Filter by User"),
    status: Optional[str] = Query(None, description="Filter by Status"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Response:
    """Download attendance report as a formatted Excel spreadsheet"""
    excel_bytes = await AttendanceService.export_excel_report(
        session=session,
        current_user=current_user,
        start_date=start_date,
        end_date=end_date,
        branch_id=branch_id,
        department=department,
        user_id=user_id,
        status_filter=status,
    )
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"attendance_report_{timestamp}.xlsx"
    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/qr", response_model=CheckinQrOut)
async def get_checkin_qr(
    branch_name: Optional[str] = Query(None, description="Optional branch name (Super Admin only)"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Get active check-in QR code configuration (Admins & Super Admins only)."""
    return await AttendanceService.get_or_create_checkin_qr(session, current_user, branch_name)


@router.put("/qr/mode", response_model=CheckinQrOut)
async def update_checkin_qr_mode(
    payload: CheckinQrModeUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Toggle check-in QR code mode between DAILY and PERMANENT (Admins & Super Admins only)."""
    return await AttendanceService.update_checkin_qr_mode(
        session, current_user, payload.qr_mode, payload.branch_name
    )


@router.post("/qr/regenerate", response_model=CheckinQrOut)
async def regenerate_checkin_qr(
    payload: Optional[CheckinQrRegenerateRequest] = None,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Generate a new check-in QR code and invalidate all previous ones (Admins & Super Admins only)."""
    branch_name = payload.branch_name if payload else None
    return await AttendanceService.regenerate_checkin_qr(session, current_user, branch_name)


@router.post("/qr/check-in", response_model=AttendanceOut, status_code=status.HTTP_201_CREATED)
async def qr_check_in(
    request: Request,
    payload: QrCheckInRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Check in by scanning the active office QR code."""
    ip_addr = get_client_ip(request)
    return await AttendanceService.check_in_with_qr(
        session=session,
        user=current_user,
        qr_token=payload.qr_token,
        note=payload.note,
        ip_address=ip_addr,
        latitude=payload.latitude,
        longitude=payload.longitude,
        accuracy=payload.accuracy,
        is_mock_location=bool(payload.is_mock_location),
        mock_reason=payload.mock_reason,
        speed=payload.speed,
    )
