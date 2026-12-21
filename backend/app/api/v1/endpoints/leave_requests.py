from typing import Any, List, Optional
import uuid
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.leave_request import (
    LeaveCalendarResponse,
    LeaveReportResponse,
    LeaveRequestCreate,
    LeaveRequestDecision,
    LeaveRequestOut,
)
from app.services.leave_request_service import LeaveRequestService

router = APIRouter()


@router.get("/report", response_model=LeaveReportResponse)
async def get_leave_report(
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    branch_id: Optional[uuid.UUID] = Query(None, description="Filter by Branch"),
    department: Optional[str] = Query(None, description="Filter by Department"),
    user_id: Optional[uuid.UUID] = Query(None, description="Filter by User"),
    status_filter: Optional[str] = Query(None, alias="status", description="PENDING, APPROVED, or REJECTED"),
    leave_type: Optional[str] = Query(None, description="PAID or UNPAID"),
    search: Optional[str] = Query(None, description="Search employee name or description"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """View leave report scoped by role hierarchy with filtering and summary."""
    return await LeaveRequestService.list_leave_report(
        session=session,
        current_user=current_user,
        start_date=start_date,
        end_date=end_date,
        branch_id=branch_id,
        department=department,
        user_id=user_id,
        status_filter=status_filter,
        leave_type=leave_type,
        search=search,
        skip=skip,
        limit=limit,
    )


@router.get("/calendar", response_model=LeaveCalendarResponse)
async def get_leave_calendar(
    month: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}$", description="YYYY-MM"),
    branch_id: Optional[uuid.UUID] = Query(None, description="Filter by Branch"),
    department: Optional[str] = Query(None, description="Filter by Department"),
    leave_type: Optional[str] = Query(None, description="PAID or UNPAID"),
    status_filter: Optional[str] = Query(None, alias="status", description="ALL, PENDING, APPROVED, or REJECTED"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Get monthly leave calendar with per-day user counts and user total leave counts."""
    return await LeaveRequestService.get_leave_calendar(
        session=session,
        current_user=current_user,
        month=month,
        branch_id=branch_id,
        department=department,
        leave_type=leave_type,
        status_filter=status_filter,
    )


@router.post("", response_model=LeaveRequestOut, status_code=status.HTTP_201_CREATED)
@router.post("/", response_model=LeaveRequestOut, status_code=status.HTTP_201_CREATED, include_in_schema=False)
async def create_leave_request(
    payload: LeaveRequestCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Create a leave request for a specific date with description (assigned to Admins & Super Admins)."""
    return await LeaveRequestService.create_leave_request(session, current_user, payload)


@router.get("/my", response_model=List[LeaveRequestOut])
async def get_my_leave_requests(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """List current user's leave requests."""
    return await LeaveRequestService.list_my_leave_requests(session, current_user)


@router.get("/pending", response_model=List[LeaveRequestOut])
async def get_pending_leave_requests(
    branch: Optional[str] = Query(None, description="Filter pending leave requests by branch"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """List all pending leave requests (Admins & Super Admins)."""
    return await LeaveRequestService.list_pending_leave_requests(session, current_user, branch)


@router.post("/{request_id}/approve", response_model=LeaveRequestOut)
async def approve_leave_request(
    request_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Approve a leave request (Admins & Super Admins)."""
    return await LeaveRequestService.approve_leave_request(session, request_id, current_user)


@router.post("/{request_id}/reject", response_model=LeaveRequestOut)
async def reject_leave_request(
    request_id: uuid.UUID,
    payload: Optional[LeaveRequestDecision] = None,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    """Reject a leave request (Admins & Super Admins)."""
    reason = payload.reason if payload else None
    return await LeaveRequestService.reject_leave_request(session, request_id, current_user, reason)
