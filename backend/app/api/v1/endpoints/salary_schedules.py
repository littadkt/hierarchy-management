from typing import Any, List
import uuid
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.user import Role, User
from app.schemas.salary_schedule import (
    SalaryScheduleCreate,
    SalaryScheduleOut,
    SalaryScheduleUpdate,
)
from app.services.salary_service import SalaryService

router = APIRouter()


@router.get("", response_model=List[SalaryScheduleOut])
async def list_salary_schedules(
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """List all available salary schedules."""
    return await SalaryService.list_schedules(session)


@router.post("", response_model=SalaryScheduleOut, status_code=status.HTTP_201_CREATED)
async def create_salary_schedule(
    payload: SalaryScheduleCreate,
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """Create a new salary schedule (Super Admin and Admin only)."""
    if current_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Super Admins and Admins can create salary schedules.",
        )
    return await SalaryService.create_schedule(session, payload)


@router.get("/{schedule_id}", response_model=SalaryScheduleOut)
async def get_salary_schedule(
    schedule_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """Get details of a specific salary schedule."""
    sched = await SalaryService.get_by_id(session, schedule_id)
    if not sched:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Salary schedule not found.",
        )
    return sched


@router.put("/{schedule_id}", response_model=SalaryScheduleOut)
async def update_salary_schedule(
    schedule_id: uuid.UUID,
    payload: SalaryScheduleUpdate,
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """Update an existing salary schedule (Super Admin and Admin only)."""
    if current_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Super Admins and Admins can update salary schedules.",
        )
    return await SalaryService.update_schedule(session, schedule_id, payload)


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_salary_schedule(
    schedule_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    """Delete a salary schedule (Super Admin and Admin only). Unlinks assigned users safely."""
    if current_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Super Admins and Admins can delete salary schedules.",
        )
    await SalaryService.delete_schedule(session, schedule_id)
