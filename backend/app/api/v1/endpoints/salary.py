from typing import Any, List, Optional
import uuid
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.user import Role, User
from app.schemas.salary_schedule import (
    SalaryCalculationOut,
    UserSalaryAssignment,
)
from app.schemas.user import UserBrief
from app.services.salary_service import SalaryService
from app.services.user_service import UserService

router = APIRouter()


@router.get("/my-salary", response_model=SalaryCalculationOut)
async def get_my_salary(
    month: Optional[str] = Query(None, description="Month in YYYY-MM format"),
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Get current logged-in employee's salary schedule details and monthly calculation statement,
    including half-day leave deductions and overtime pay.
    """
    return await SalaryService.calculate_user_salary(session, current_user, month)


@router.get("/overview", response_model=List[SalaryCalculationOut])
async def get_salary_overview(
    month: Optional[str] = Query(None, description="Month in YYYY-MM format"),
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Get monthly salary calculation breakdown for all manageable users under caller's hierarchy scope.
    Restricted to Super Admin, Admin, and In-Charge.
    """
    if current_user.role not in [Role.SUPER_ADMIN, Role.ADMIN, Role.IN_CHARGE]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only managers and administrators can view salary overviews.",
        )
    return await SalaryService.calculate_monthly_overview(session, current_user, month)


@router.get("/users/{user_id}", response_model=SalaryCalculationOut)
async def get_user_salary(
    user_id: uuid.UUID,
    month: Optional[str] = Query(None, description="Month in YYYY-MM format"),
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Get salary calculation breakdown for a specific user.
    Accessible by Super Admin, Admin, or the user themselves.
    """
    if current_user.id != user_id and current_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to view this employee's salary statement.",
        )

    target_user = await UserService.get_by_id(session, user_id)
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    if current_user.id != user_id and current_user.role == Role.ADMIN:
        if target_user.role == Role.SUPER_ADMIN:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admins cannot view Super Admin salary statements.",
            )
        if current_user.branch and current_user.branch.strip():
            if (target_user.branch or "").strip().lower() != current_user.branch.strip().lower():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Admins can only view salary statements for users in their branch ('{current_user.branch}').",
                )

    return await SalaryService.calculate_user_salary(session, target_user, month)


@router.put("/users/{user_id}/schedule", response_model=UserBrief)
async def assign_user_salary_schedule(
    user_id: uuid.UUID,
    payload: UserSalaryAssignment,
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Assign or unassign a salary schedule for a specific user.
    Restricted to Super Admin and Admin.
    """
    updated_user = await SalaryService.assign_user_schedule(
        session, current_user, user_id, payload.salary_schedule_id
    )
    return updated_user
