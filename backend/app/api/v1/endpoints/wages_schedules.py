from typing import Any, List
import uuid
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.user import Role, User
from app.models.wages_schedule import WagesSchedule
from app.schemas.wages_schedule import (
    WagesScheduleCreate,
    WagesScheduleOut,
    WagesScheduleUpdate,
)

router = APIRouter()


@router.get("", response_model=List[WagesScheduleOut])
async def list_wages_schedules(
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """List all active wages schedules."""
    stmt = select(WagesSchedule).where(WagesSchedule.is_active == True).order_by(WagesSchedule.name.asc())
    return list((await session.execute(stmt)).scalars().all())


@router.post("", response_model=WagesScheduleOut, status_code=status.HTTP_201_CREATED)
async def create_wages_schedule(
    payload: WagesScheduleCreate,
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """Create a new wages schedule (Super Admin and Admin only)."""
    if current_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Super Admins and Admins can create wages schedules.",
        )
    existing = (
        await session.execute(select(WagesSchedule).where(WagesSchedule.name == payload.name.strip()))
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Wages schedule '{payload.name}' already exists.",
        )
    sched = WagesSchedule(
        name=payload.name.strip(),
        daily_wage=payload.daily_wage,
        daily_working_hours=payload.daily_working_hours,
        overtime_rate_multiplier=payload.overtime_rate_multiplier,
        description=payload.description.strip() if payload.description else None,
    )
    session.add(sched)
    await session.commit()
    await session.refresh(sched)
    return sched


@router.put("/{schedule_id}", response_model=WagesScheduleOut)
async def update_wages_schedule(
    schedule_id: uuid.UUID,
    payload: WagesScheduleUpdate,
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """Update an existing wages schedule (Super Admin and Admin only)."""
    if current_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Super Admins and Admins can update wages schedules.",
        )
    sched = (
        await session.execute(select(WagesSchedule).where(WagesSchedule.id == schedule_id))
    ).scalar_one_or_none()
    if not sched:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Wages schedule not found.")

    if payload.name is not None:
        sched.name = payload.name.strip()
    if payload.daily_wage is not None:
        sched.daily_wage = payload.daily_wage
    if payload.daily_working_hours is not None:
        sched.daily_working_hours = payload.daily_working_hours
    if payload.overtime_rate_multiplier is not None:
        sched.overtime_rate_multiplier = payload.overtime_rate_multiplier
    if payload.description is not None:
        sched.description = payload.description.strip() or None
    if payload.is_active is not None:
        sched.is_active = payload.is_active

    await session.commit()
    await session.refresh(sched)
    return sched


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_wages_schedule(
    schedule_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    """Delete a wages schedule (Super Admin and Admin only)."""
    if current_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Super Admins and Admins can delete wages schedules.",
        )
    sched = (
        await session.execute(select(WagesSchedule).where(WagesSchedule.id == schedule_id))
    ).scalar_one_or_none()
    if not sched:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Wages schedule not found.")
    await session.delete(sched)
    await session.commit()
