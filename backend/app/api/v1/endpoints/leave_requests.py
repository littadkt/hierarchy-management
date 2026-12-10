from typing import Any, List, Optional
import uuid
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.leave_request import LeaveRequestCreate, LeaveRequestDecision, LeaveRequestOut
from app.services.leave_request_service import LeaveRequestService

router = APIRouter()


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
