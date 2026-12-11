from datetime import datetime, timezone
import logging
from typing import List, Optional
import uuid
from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.attendance import Attendance, AttendanceStatus
from app.models.salary_schedule import SalarySchedule
from app.models.user import Role, User
from app.schemas.salary_schedule import (
    SalaryCalculationOut,
    SalaryScheduleCreate,
    SalaryScheduleOut,
    SalaryScheduleUpdate,
)

logger = logging.getLogger(__name__)


class SalaryService:
    @staticmethod
    async def list_schedules(session: AsyncSession) -> List[SalaryScheduleOut]:
        """Fetch all salary schedules along with assigned user counts."""
        stmt = (
            select(
                SalarySchedule,
                func.count(User.id).label("assigned_users_count"),
            )
            .outerjoin(User, User.salary_schedule_id == SalarySchedule.id)
            .group_by(SalarySchedule.id)
            .order_by(SalarySchedule.name.asc())
        )
        results = (await session.execute(stmt)).all()

        schedules_out: List[SalaryScheduleOut] = []
        for sched, count in results:
            schedules_out.append(
                SalaryScheduleOut(
                    id=sched.id,
                    name=sched.name,
                    monthly_basic_salary=sched.monthly_basic_salary,
                    monthly_working_days=sched.monthly_working_days,
                    daily_working_hours=sched.daily_working_hours,
                    overtime_rate_multiplier=sched.overtime_rate_multiplier,
                    description=sched.description,
                    is_active=sched.is_active,
                    per_day_salary=sched.per_day_salary,
                    per_hour_salary=sched.per_hour_salary,
                    overtime_hourly_salary=sched.overtime_hourly_salary,
                    assigned_users_count=count or 0,
                    created_at=sched.created_at,
                    updated_at=sched.updated_at,
                )
            )
        return schedules_out

    @staticmethod
    async def get_by_id(session: AsyncSession, schedule_id: uuid.UUID) -> Optional[SalarySchedule]:
        stmt = select(SalarySchedule).where(SalarySchedule.id == schedule_id)
        return (await session.execute(stmt)).scalar_one_or_none()

    @staticmethod
    async def create_schedule(
        session: AsyncSession, payload: SalaryScheduleCreate
    ) -> SalaryScheduleOut:
        # Check uniqueness by name (case-insensitive)
        clean_name = payload.name.strip()
        stmt = select(SalarySchedule).where(
            func.lower(SalarySchedule.name) == clean_name.lower()
        )
        existing = (await session.execute(stmt)).scalar_one_or_none()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Salary schedule with name '{clean_name}' already exists.",
            )

        schedule = SalarySchedule(
            name=clean_name,
            monthly_basic_salary=payload.monthly_basic_salary,
            monthly_working_days=payload.monthly_working_days,
            daily_working_hours=payload.daily_working_hours,
            overtime_rate_multiplier=payload.overtime_rate_multiplier,
            description=payload.description.strip() if payload.description else None,
            is_active=payload.is_active,
        )
        session.add(schedule)
        await session.commit()
        await session.refresh(schedule)

        return SalaryScheduleOut(
            id=schedule.id,
            name=schedule.name,
            monthly_basic_salary=schedule.monthly_basic_salary,
            monthly_working_days=schedule.monthly_working_days,
            daily_working_hours=schedule.daily_working_hours,
            overtime_rate_multiplier=schedule.overtime_rate_multiplier,
            description=schedule.description,
            is_active=schedule.is_active,
            per_day_salary=schedule.per_day_salary,
            per_hour_salary=schedule.per_hour_salary,
            overtime_hourly_salary=schedule.overtime_hourly_salary,
            assigned_users_count=0,
            created_at=schedule.created_at,
            updated_at=schedule.updated_at,
        )

    @staticmethod
    async def update_schedule(
        session: AsyncSession,
        schedule_id: uuid.UUID,
        payload: SalaryScheduleUpdate,
    ) -> SalaryScheduleOut:
        schedule = await SalaryService.get_by_id(session, schedule_id)
        if not schedule:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Salary schedule not found.",
            )

        if payload.name is not None and payload.name.strip().lower() != schedule.name.lower():
            clean_name = payload.name.strip()
            stmt = select(SalarySchedule).where(
                func.lower(SalarySchedule.name) == clean_name.lower(),
                SalarySchedule.id != schedule_id,
            )
            existing = (await session.execute(stmt)).scalar_one_or_none()
            if existing:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Another salary schedule with name '{clean_name}' already exists.",
                )
            schedule.name = clean_name

        if payload.monthly_basic_salary is not None:
            schedule.monthly_basic_salary = payload.monthly_basic_salary
        if payload.monthly_working_days is not None:
            schedule.monthly_working_days = payload.monthly_working_days
        if payload.daily_working_hours is not None:
            schedule.daily_working_hours = payload.daily_working_hours
        if payload.overtime_rate_multiplier is not None:
            schedule.overtime_rate_multiplier = payload.overtime_rate_multiplier
        if payload.description is not None:
            schedule.description = payload.description.strip() if payload.description else None
        if payload.is_active is not None:
            schedule.is_active = payload.is_active

        schedule.updated_at = datetime.now(timezone.utc)
        await session.commit()
        await session.refresh(schedule)

        # Count assigned users
        count_stmt = select(func.count(User.id)).where(User.salary_schedule_id == schedule_id)
        count = (await session.execute(count_stmt)).scalar_one() or 0

        return SalaryScheduleOut(
            id=schedule.id,
            name=schedule.name,
            monthly_basic_salary=schedule.monthly_basic_salary,
            monthly_working_days=schedule.monthly_working_days,
            daily_working_hours=schedule.daily_working_hours,
            overtime_rate_multiplier=schedule.overtime_rate_multiplier,
            description=schedule.description,
            is_active=schedule.is_active,
            per_day_salary=schedule.per_day_salary,
            per_hour_salary=schedule.per_hour_salary,
            overtime_hourly_salary=schedule.overtime_hourly_salary,
            assigned_users_count=count,
            created_at=schedule.created_at,
            updated_at=schedule.updated_at,
        )

    @staticmethod
    async def delete_schedule(session: AsyncSession, schedule_id: uuid.UUID) -> None:
        schedule = await SalaryService.get_by_id(session, schedule_id)
        if not schedule:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Salary schedule not found.",
            )

        # Unlink users safely
        await session.execute(
            update(User).where(User.salary_schedule_id == schedule_id).values(salary_schedule_id=None)
        )
        await session.delete(schedule)
        await session.commit()

    @staticmethod
    async def assign_user_schedule(
        session: AsyncSession,
        operator: User,
        user_id: uuid.UUID,
        salary_schedule_id: Optional[uuid.UUID],
    ) -> User:
        """Assign or unassign a salary schedule for a user. Restricted to Admin and Super Admin."""
        if operator.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Super Admins and Admins can assign salary schedules to users.",
            )

        stmt = (
            select(User)
            .where(User.id == user_id)
            .options(
                selectinload(User.salary_schedule),
                selectinload(User.schedule),
                selectinload(User.manager),
            )
        )
        target = (await session.execute(stmt)).scalar_one_or_none()
        if not target:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found.",
            )

        if operator.role == Role.ADMIN and target.role in [Role.SUPER_ADMIN, Role.ADMIN] and operator.id != target.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admins cannot assign salary schedules to other Admins or Super Admins.",
            )

        if operator.role == Role.ADMIN and operator.branch and operator.branch.strip():
            if (target.branch or "").strip().lower() != operator.branch.strip().lower():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Admins can only assign salary schedules to users in their branch ('{operator.branch}').",
                )

        if salary_schedule_id:
            sched = await SalaryService.get_by_id(session, salary_schedule_id)
            if not sched:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Selected salary schedule not found.",
                )
            target.salary_schedule_id = sched.id
            target.salary_schedule = sched
        else:
            target.salary_schedule_id = None
            target.salary_schedule = None

        await session.commit()
        await session.refresh(target)
        return target

    @staticmethod
    async def calculate_user_salary(
        session: AsyncSession,
        user: User,
        month_str: Optional[str] = None,
    ) -> SalaryCalculationOut:
        """
        Calculate monthly salary statement for a user based on their assigned salary schedule
        and attendance records in month_str (YYYY-MM).
        Considers full day presence, half day leave (0.5 day salary), on-leave days,
        and overtime hours beyond daily working hours.
        """
        local_now = datetime.now().astimezone()
        if not month_str:
            month_str = local_now.strftime("%Y-%m")
        else:
            month_str = month_str.strip()

        # Ensure salary_schedule is loaded
        sched = user.salary_schedule
        if not sched and user.salary_schedule_id:
            sched = await SalaryService.get_by_id(session, user.salary_schedule_id)
            user.salary_schedule = sched

        # If user has no salary schedule assigned
        if not sched:
            return SalaryCalculationOut(
                user_id=user.id,
                full_name=user.full_name,
                email=user.email,
                role=user.role.value if hasattr(user.role, "value") else str(user.role),
                branch=user.branch,
                department=user.department,
                salary_schedule_id=None,
                salary_schedule_name=None,
                month=month_str,
                has_salary_schedule=False,
                monthly_basic_salary=0.0,
                monthly_working_days=0.0,
                daily_working_hours=0.0,
                overtime_rate_multiplier=1.0,
                per_day_salary=0.0,
                per_hour_salary=0.0,
                overtime_hourly_salary=0.0,
                present_days=0.0,
                half_days=0.0,
                leave_days=0.0,
                effective_working_days=0.0,
                total_hours_worked=0.0,
                total_overtime_hours=0.0,
                half_day_deduction=0.0,
                leave_deduction=0.0,
                earned_basic_salary=0.0,
                overtime_pay=0.0,
                net_salary=0.0,
            )

        # Rate parameters
        monthly_basic = sched.monthly_basic_salary
        working_days = sched.monthly_working_days
        daily_hours = sched.daily_working_hours
        ot_multiplier = sched.overtime_rate_multiplier
        per_day = sched.per_day_salary
        per_hour = sched.per_hour_salary
        ot_hourly = sched.overtime_hourly_salary

        # Fetch attendance records for this month
        stmt = (
            select(Attendance)
            .where(
                Attendance.user_id == user.id,
                Attendance.date.like(f"{month_str}%"),
            )
            .order_by(Attendance.date.asc())
        )
        records = (await session.execute(stmt)).scalars().all()

        present_days = 0.0
        half_days = 0.0
        leave_days = 0.0
        paid_leave_days = 0.0
        total_hours_worked = 0.0
        total_overtime_hours = 0.0

        for rec in records:
            hrs = rec.total_hours or 0.0
            total_hours_worked += hrs

            if rec.status == AttendanceStatus.HALF_DAY:
                half_days += 1.0
            elif rec.status == AttendanceStatus.ON_LEAVE:
                leave_days += 1.0
            elif rec.status == AttendanceStatus.PAID_LEAVE:
                paid_leave_days += 1.0
            elif rec.status in [AttendanceStatus.PRESENT, AttendanceStatus.CHECKED_IN, AttendanceStatus.LATE]:
                present_days += 1.0

            # Overtime calculation:
            # - If overtime_status == "APPROVED", use approved overtime_hours
            # - If overtime_status in ("PENDING", "REJECTED", "AUTO_CLOSED"), overtime is 0.0
            # - Legacy fallback ("NONE"): hours beyond daily_working_hours
            ot_status = getattr(rec, "overtime_status", "NONE") or "NONE"
            if ot_status == "APPROVED":
                total_overtime_hours += round(rec.overtime_hours or 0.0, 2)
            elif ot_status == "NONE" and hrs > daily_hours:
                ot_hrs = round(hrs - daily_hours, 2)
                total_overtime_hours += ot_hrs

            # Add early check-in overtime if enabled for the user
            early_ot = getattr(rec, "early_overtime_hours", 0.0) or 0.0
            if early_ot > 0:
                total_overtime_hours += round(early_ot, 2)

        # Effective working days: 1 full day for present/late/checked_in/paid_leave, 0.5 for half day
        effective_working_days = round(present_days + paid_leave_days + (0.5 * half_days), 2)

        # Monetary calculations:
        # Half day deduction: 0.5 * per_day_salary per half day
        half_day_deduction = round(half_days * (per_day * 0.5), 2)
        leave_deduction = round(leave_days * per_day, 2)
        earned_basic_salary = round(effective_working_days * per_day, 2)
        overtime_pay = round(total_overtime_hours * ot_hourly, 2)
        net_salary = round(earned_basic_salary + overtime_pay, 2)

        return SalaryCalculationOut(
            user_id=user.id,
            full_name=user.full_name,
            email=user.email,
            role=user.role.value if hasattr(user.role, "value") else str(user.role),
            branch=user.branch,
            department=user.department,
            salary_schedule_id=sched.id,
            salary_schedule_name=sched.name,
            month=month_str,
            has_salary_schedule=True,
            monthly_basic_salary=monthly_basic,
            monthly_working_days=working_days,
            daily_working_hours=daily_hours,
            overtime_rate_multiplier=ot_multiplier,
            per_day_salary=per_day,
            per_hour_salary=per_hour,
            overtime_hourly_salary=ot_hourly,
            present_days=present_days,
            half_days=half_days,
            leave_days=leave_days,
            paid_leave_days=paid_leave_days,
            effective_working_days=effective_working_days,
            total_hours_worked=round(total_hours_worked, 2),
            total_overtime_hours=round(total_overtime_hours, 2),
            half_day_deduction=half_day_deduction,
            leave_deduction=leave_deduction,
            earned_basic_salary=earned_basic_salary,
            overtime_pay=overtime_pay,
            net_salary=net_salary,
        )

    @staticmethod
    async def calculate_monthly_overview(
        session: AsyncSession,
        operator: User,
        month_str: Optional[str] = None,
    ) -> List[SalaryCalculationOut]:
        """Generate salary statements for all manageable users under operator's scope."""
        from app.services.user_service import UserService

        manageable_users = await UserService.get_manageable_users(session, operator)
        statements: List[SalaryCalculationOut] = []

        for u in manageable_users:
            stmt = await SalaryService.calculate_user_salary(session, u, month_str)
            statements.append(stmt)

        return statements
