from datetime import datetime, timezone
import logging
from typing import List, Optional
import uuid
from fastapi import HTTPException, status
from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.core.broadcaster import broadcaster
from app.models.attendance import Attendance, AttendanceStatus
from app.models.leave_request import LeaveRequest
from app.models.user import Role, User
from app.schemas.leave_request import LeaveRequestCreate

logger = logging.getLogger(__name__)


class LeaveRequestService:
    @staticmethod
    async def create_leave_request(
        session: AsyncSession,
        user: User,
        payload: LeaveRequestCreate,
    ) -> LeaveRequest:
        """Create a leave request for a specific date and assign/notify Admins and Super Admins."""
        try:
            datetime.strptime(payload.leave_date.strip(), "%Y-%m-%d")
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid leave_date format. Expected YYYY-MM-DD.",
            )

        clean_desc = payload.description.strip()
        if not clean_desc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Leave description is required.",
            )

        existing_stmt = select(LeaveRequest).where(
            LeaveRequest.user_id == user.id,
            LeaveRequest.leave_date == payload.leave_date.strip(),
            LeaveRequest.status.in_(["PENDING", "APPROVED"]),
        )
        existing = (await session.execute(existing_stmt)).scalar_one_or_none()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"You already have a {existing.status.lower()} leave request for {payload.leave_date}.",
            )

        req = LeaveRequest(
            user_id=user.id,
            leave_date=payload.leave_date.strip(),
            description=clean_desc,
            is_paid_leave=payload.is_paid_leave,
            status="PENDING",
        )
        session.add(req)
        await session.commit()
        await session.refresh(req)

        # Notify Admins (in user's branch) and Super Admins
        try:
            from app.services.notification_service import NotificationService

            user_branch_clean = user.branch.strip().lower() if user.branch and user.branch.strip() else None
            notif_conditions = [
                User.role == Role.SUPER_ADMIN,
                and_(
                    User.role == Role.ADMIN,
                    or_(
                        func.lower(func.trim(User.branch)) == user_branch_clean,
                        User.branch.is_(None),
                    ) if user_branch_clean else True,
                ),
            ]
            admin_stmt = select(User).where(
                or_(*notif_conditions),
                User.is_active == True,
                User.id != user.id,
            )
            admins = (await session.execute(admin_stmt)).scalars().all()
            leave_kind = "Paid Leave" if req.is_paid_leave else "Leave"
            notif_title = f"{leave_kind} Request Submitted"
            notif_msg = f"{user.full_name} ({user.branch or 'General'}) requested {leave_kind.lower()} for {req.leave_date}: {clean_desc}"
            for adm in admins:
                try:
                    await NotificationService.create(
                        session=session,
                        user_id=adm.id,
                        title=notif_title,
                        message=notif_msg,
                        notification_type="LEAVE_REQUEST_SUBMITTED",
                        link="/approvals?tab=leaves",
                    )
                except Exception as ex:
                    logger.error(f"Failed to deliver leave request notification to admin {adm.id}: {ex}")

            await broadcaster.broadcast(
                "LEAVE_REQUEST_CREATED",
                {
                    "leave_request_id": str(req.id),
                    "user_id": str(user.id),
                    "user_name": user.full_name,
                    "leave_date": req.leave_date,
                    "is_paid_leave": req.is_paid_leave,
                    "branch": user.branch,
                },
            )
        except Exception as ex:
            logger.error(f"Failed to broadcast leave request creation: {ex}")

        return req

    @staticmethod
    async def list_my_leave_requests(
        session: AsyncSession,
        user: User,
    ) -> List[LeaveRequest]:
        stmt = (
            select(LeaveRequest)
            .options(selectinload(LeaveRequest.user), selectinload(LeaveRequest.reviewed_by))
            .where(LeaveRequest.user_id == user.id)
            .order_by(desc(LeaveRequest.leave_date), desc(LeaveRequest.created_at))
        )
        return list((await session.execute(stmt)).scalars().all())

    @staticmethod
    async def list_pending_leave_requests(
        session: AsyncSession,
        current_user: User,
        branch: Optional[str] = None,
    ) -> List[LeaveRequest]:
        if current_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can view pending leave requests.",
            )

        user_alias = aliased(User)
        stmt = (
            select(LeaveRequest)
            .join(user_alias, LeaveRequest.user_id == user_alias.id)
            .options(selectinload(LeaveRequest.user), selectinload(LeaveRequest.reviewed_by))
            .where(LeaveRequest.status == "PENDING")
            .order_by(desc(LeaveRequest.created_at))
        )

        if current_user.role == Role.ADMIN and current_user.branch and current_user.branch.strip():
            admin_branch_clean = current_user.branch.strip().lower()
            stmt = stmt.where(func.lower(func.trim(user_alias.branch)) == admin_branch_clean)

        if branch and branch.strip() and branch.strip().upper() != "ALL":
            b_clean = branch.strip().lower()
            stmt = stmt.where(func.lower(func.trim(user_alias.branch)) == b_clean)

        return list((await session.execute(stmt)).scalars().all())

    @staticmethod
    async def approve_leave_request(
        session: AsyncSession,
        request_id: uuid.UUID,
        admin_user: User,
    ) -> LeaveRequest:
        if admin_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can approve leave requests.",
            )

        stmt = (
            select(LeaveRequest)
            .options(selectinload(LeaveRequest.user), selectinload(LeaveRequest.reviewed_by))
            .where(LeaveRequest.id == request_id)
        )
        req = (await session.execute(stmt)).scalar_one_or_none()
        if not req:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Leave request not found.",
            )

        if admin_user.role == Role.ADMIN and admin_user.branch and admin_user.branch.strip():
            target_branch = (req.user.branch or "").strip().lower() if req.user else ""
            if target_branch != admin_user.branch.strip().lower():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Admins can only approve leave requests for users in their branch ('{admin_user.branch}').",
                )

        now_utc = datetime.now(timezone.utc)
        req.status = "APPROVED"
        req.reviewed_by_id = admin_user.id
        req.reviewed_at = now_utc
        req.rejection_reason = None
        req.updated_at = now_utc

        # Synchronize Attendance record for the requested leave_date
        leave_status = AttendanceStatus.PAID_LEAVE if req.is_paid_leave else AttendanceStatus.ON_LEAVE
        note_prefix = "[PAID LEAVE]" if req.is_paid_leave else "[ON LEAVE]"
        att_stmt = select(Attendance).where(
            Attendance.user_id == req.user_id,
            Attendance.date == req.leave_date,
        )
        att = (await session.execute(att_stmt)).scalar_one_or_none()
        if not att:
            att = Attendance(
                user_id=req.user_id,
                date=req.leave_date,
                check_in_time=now_utc,
                status=leave_status,
                check_in_note=f"{note_prefix} {req.description}"[:255],
            )
            session.add(att)
        else:
            att.status = leave_status
            att.check_in_note = f"{note_prefix} {req.description}"[:255]

        # Update user's is_on_leave flag if the leave date is today
        today_str = datetime.now().astimezone().strftime("%Y-%m-%d")
        if req.user and req.leave_date == today_str:
            req.user.is_on_leave = True
            req.user.leave_date = req.leave_date
            req.user.leave_reason = req.description

        from app.services.user_service import UserService
        await UserService.cleanup_pending_recurring_tasks_on_leave(session, req.user_id, req.leave_date)

        await session.commit()
        await session.refresh(req)

        try:
            from app.services.notification_service import NotificationService
            await NotificationService.create(
                session=session,
                user_id=req.user_id,
                title="Leave Request Approved",
                message=f"Your leave request for {req.leave_date} was approved by {admin_user.full_name}.",
                notification_type="LEAVE_REQUEST_DECIDED",
                link="/attendance",
            )
        except Exception as ex:
            logger.error(f"Failed to send leave approval notification: {ex}")

        await broadcaster.broadcast(
            "LEAVE_REQUEST_UPDATED",
            {"leave_request_id": str(req.id), "user_id": str(req.user_id), "status": "APPROVED"},
        )
        return req

    @staticmethod
    async def reject_leave_request(
        session: AsyncSession,
        request_id: uuid.UUID,
        admin_user: User,
        reason: Optional[str] = None,
    ) -> LeaveRequest:
        if admin_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can reject leave requests.",
            )

        stmt = (
            select(LeaveRequest)
            .options(selectinload(LeaveRequest.user), selectinload(LeaveRequest.reviewed_by))
            .where(LeaveRequest.id == request_id)
        )
        req = (await session.execute(stmt)).scalar_one_or_none()
        if not req:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Leave request not found.",
            )

        if admin_user.role == Role.ADMIN and admin_user.branch and admin_user.branch.strip():
            target_branch = (req.user.branch or "").strip().lower() if req.user else ""
            if target_branch != admin_user.branch.strip().lower():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Admins can only reject leave requests for users in their branch ('{admin_user.branch}').",
                )

        now_utc = datetime.now(timezone.utc)
        clean_reason = reason.strip() if reason and reason.strip() else "Leave request rejected"
        req.status = "REJECTED"
        req.reviewed_by_id = admin_user.id
        req.reviewed_at = now_utc
        req.rejection_reason = clean_reason
        req.updated_at = now_utc

        await session.commit()
        await session.refresh(req)

        try:
            from app.services.notification_service import NotificationService
            await NotificationService.create(
                session=session,
                user_id=req.user_id,
                title="Leave Request Rejected",
                message=f"Your leave request for {req.leave_date} was rejected by {admin_user.full_name}. Reason: {clean_reason}",
                notification_type="LEAVE_REQUEST_DECIDED",
                link="/attendance",
            )
        except Exception as ex:
            logger.error(f"Failed to send leave rejection notification: {ex}")

        await broadcaster.broadcast(
            "LEAVE_REQUEST_UPDATED",
            {"leave_request_id": str(req.id), "user_id": str(req.user_id), "status": "REJECTED"},
        )
        return req

    @staticmethod
    async def list_leave_report(
        session: AsyncSession,
        current_user: User,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        branch_id: Optional[uuid.UUID] = None,
        department: Optional[str] = None,
        user_id: Optional[uuid.UUID] = None,
        status_filter: Optional[str] = None,
        leave_type: Optional[str] = None,
        search: Optional[str] = None,
        skip: int = 0,
        limit: int = 50,
    ) -> dict:
        from app.models.branch import Branch
        from app.schemas.leave_request import LeaveReportSummary

        user_alias = aliased(User)
        conds = []

        # Hierarchy scoping
        if current_user.role == Role.SUPER_ADMIN:
            pass
        elif current_user.role == Role.ADMIN:
            if current_user.branch and current_user.branch.strip():
                conds.append(
                    func.lower(func.trim(user_alias.branch)) == current_user.branch.strip().lower()
                )
        elif current_user.role in (Role.IN_CHARGE, Role.TEAM_LEADER):
            conds.append(
                or_(
                    LeaveRequest.user_id == current_user.id,
                    user_alias.manager_id == current_user.id,
                )
            )
        else:
            conds.append(LeaveRequest.user_id == current_user.id)

        if start_date and start_date.strip():
            conds.append(LeaveRequest.leave_date >= start_date.strip())
        if end_date and end_date.strip():
            conds.append(LeaveRequest.leave_date <= end_date.strip())

        if branch_id:
            b_obj = (
                await session.execute(select(Branch).where(Branch.id == branch_id))
            ).scalar_one_or_none()
            if b_obj:
                branch_vals = [b_obj.name.strip().lower()]
                if b_obj.code and b_obj.code.strip():
                    branch_vals.append(b_obj.code.strip().lower())
                conds.append(func.lower(func.trim(user_alias.branch)).in_(branch_vals))

        if department and department.strip():
            conds.append(
                func.lower(func.trim(user_alias.department)) == department.strip().lower()
            )

        if user_id and current_user.role != Role.STAFF:
            conds.append(LeaveRequest.user_id == user_id)

        if status_filter and status_filter.strip() and status_filter.strip().upper() != "ALL":
            conds.append(LeaveRequest.status == status_filter.strip().upper())

        if leave_type and leave_type.strip() and leave_type.strip().upper() != "ALL":
            lt = leave_type.strip().upper()
            if lt == "PAID":
                conds.append(LeaveRequest.is_paid_leave.is_(True))
            elif lt == "UNPAID":
                conds.append(LeaveRequest.is_paid_leave.is_(False))

        if search and search.strip():
            term = f"%{search.strip()}%"
            conds.append(
                or_(
                    user_alias.full_name.ilike(term),
                    user_alias.email.ilike(term),
                    LeaveRequest.description.ilike(term),
                )
            )

        base_stmt = (
            select(LeaveRequest)
            .join(user_alias, LeaveRequest.user_id == user_alias.id)
        )
        if conds:
            base_stmt = base_stmt.where(and_(*conds))

        all_matching = (
            await session.execute(
                base_stmt.options(
                    selectinload(LeaveRequest.user),
                    selectinload(LeaveRequest.reviewed_by),
                ).order_by(desc(LeaveRequest.leave_date), desc(LeaveRequest.created_at))
            )
        ).scalars().all()

        total = len(all_matching)
        pending_count = sum(1 for r in all_matching if r.status == "PENDING")
        approved_count = sum(1 for r in all_matching if r.status == "APPROVED")
        rejected_count = sum(1 for r in all_matching if r.status == "REJECTED")
        paid_count = sum(1 for r in all_matching if r.is_paid_leave)
        unpaid_count = sum(1 for r in all_matching if not r.is_paid_leave)

        paged_items = all_matching[skip : skip + limit]

        return {
            "items": paged_items,
            "total": total,
            "skip": skip,
            "limit": limit,
            "summary": LeaveReportSummary(
                total_requests=total,
                pending_count=pending_count,
                approved_count=approved_count,
                rejected_count=rejected_count,
                paid_count=paid_count,
                unpaid_count=unpaid_count,
            ),
        }

    @staticmethod
    async def get_leave_calendar(
        session: AsyncSession,
        current_user: User,
        month: Optional[str] = None,
        branch_id: Optional[uuid.UUID] = None,
        department: Optional[str] = None,
        leave_type: Optional[str] = None,
        status_filter: Optional[str] = None,
    ) -> dict:
        import calendar as py_calendar
        from collections import defaultdict
        from app.models.branch import Branch
        from app.schemas.leave_request import LeaveCalendarDay, LeaveCalendarUserItem

        now_local = datetime.now().astimezone()
        target_month = month.strip() if month and month.strip() else now_local.strftime("%Y-%m")
        try:
            year_num, month_num = map(int, target_month.split("-"))
            last_day_num = py_calendar.monthrange(year_num, month_num)[1]
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid month format. Expected YYYY-MM.",
            )

        month_start = f"{year_num:04d}-{month_num:02d}-01"
        month_end = f"{year_num:04d}-{month_num:02d}-{last_day_num:02d}"

        branch_vals: list[str] | None = None
        if branch_id:
            b_obj = (
                await session.execute(select(Branch).where(Branch.id == branch_id))
            ).scalar_one_or_none()
            if b_obj:
                branch_vals = [b_obj.name.strip().lower()]
                if b_obj.code and b_obj.code.strip():
                    branch_vals.append(b_obj.code.strip().lower())

        def _scope_user_filters(u_alias):
            c = []
            if current_user.role == Role.SUPER_ADMIN:
                pass
            elif current_user.role == Role.ADMIN:
                if current_user.branch and current_user.branch.strip():
                    c.append(func.lower(func.trim(u_alias.branch)) == current_user.branch.strip().lower())
            elif current_user.role in (Role.IN_CHARGE, Role.TEAM_LEADER):
                c.append(or_(u_alias.id == current_user.id, u_alias.manager_id == current_user.id))
            else:
                c.append(u_alias.id == current_user.id)

            if branch_vals:
                c.append(func.lower(func.trim(u_alias.branch)).in_(branch_vals))
            if department and department.strip():
                c.append(func.lower(func.trim(u_alias.department)) == department.strip().lower())
            return c

        normalized_status = (status_filter or "ALL").strip().upper()

        # 1. Attendance leave records in the target month (only when ALL or APPROVED)
        att_rows = []
        if normalized_status in ("ALL", "APPROVED", ""):
            u_att = aliased(User)
            att_conds = [
                Attendance.date >= month_start,
                Attendance.date <= month_end,
                Attendance.status.in_([AttendanceStatus.ON_LEAVE.value, AttendanceStatus.PAID_LEAVE.value]),
                *_scope_user_filters(u_att),
            ]
            att_rows = (
                await session.execute(
                    select(Attendance)
                    .join(u_att, Attendance.user_id == u_att.id)
                    .options(selectinload(Attendance.user))
                    .where(and_(*att_conds))
                )
            ).scalars().all()

        # 2. Leave requests in the target month (PENDING + APPROVED by default, or specific status)
        u_lr = aliased(User)
        lr_statuses = (
            [normalized_status]
            if normalized_status in ("PENDING", "APPROVED", "REJECTED")
            else ["APPROVED", "PENDING"]
        )
        lr_conds = [
            LeaveRequest.leave_date >= month_start,
            LeaveRequest.leave_date <= month_end,
            LeaveRequest.status.in_(lr_statuses),
            *_scope_user_filters(u_lr),
        ]
        lr_rows = (
            await session.execute(
                select(LeaveRequest)
                .join(u_lr, LeaveRequest.user_id == u_lr.id)
                .options(selectinload(LeaveRequest.user))
                .where(and_(*lr_conds))
            )
        ).scalars().all()

        # Merge unique (date, user_id) entries
        # key: (date, user_id) -> dict
        by_day_user: dict[tuple[str, uuid.UUID], dict] = {}

        for att in att_rows:
            if not att.user:
                continue
            is_paid = att.status == AttendanceStatus.PAID_LEAVE.value
            by_day_user[(att.date, att.user_id)] = {
                "user": att.user,
                "is_paid_leave": is_paid,
                "reason": att.check_in_note or att.rejection_reason or ("Paid Leave" if is_paid else "Marked on Leave"),
                "source": "ATTENDANCE",
                "leave_status": "APPROVED",
            }

        for lr in lr_rows:
            if not lr.user:
                continue
            key = (lr.leave_date, lr.user_id)
            if key not in by_day_user:
                by_day_user[key] = {
                    "user": lr.user,
                    "is_paid_leave": bool(lr.is_paid_leave),
                    "reason": lr.description,
                    "source": "LEAVE_REQUEST",
                    "leave_status": lr.status,
                }
            else:
                if lr.description:
                    by_day_user[key]["reason"] = lr.description
                if lr.is_paid_leave:
                    by_day_user[key]["is_paid_leave"] = True

        # Optional leave_type filter
        lt_filter = (leave_type or "").strip().upper()
        if lt_filter in ("PAID", "UNPAID"):
            want_paid = lt_filter == "PAID"
            by_day_user = {
                k: v for k, v in by_day_user.items() if v["is_paid_leave"] == want_paid
            }

        # Compute overall & month leave totals for all users appearing in this calendar
        involved_user_ids = list({uid for (_, uid) in by_day_user.keys()})
        user_totals: dict[uuid.UUID, dict[str, int]] = defaultdict(
            lambda: {"total": 0, "month": 0, "paid": 0, "unpaid": 0}
        )

        if involved_user_ids:
            all_att_leaves = (
                await session.execute(
                    select(Attendance.user_id, Attendance.date, Attendance.status).where(
                        Attendance.user_id.in_(involved_user_ids),
                        Attendance.status.in_(
                            [AttendanceStatus.ON_LEAVE.value, AttendanceStatus.PAID_LEAVE.value]
                        ),
                    )
                )
            ).all()

            all_lr_leaves = (
                await session.execute(
                    select(LeaveRequest.user_id, LeaveRequest.leave_date, LeaveRequest.is_paid_leave).where(
                        LeaveRequest.user_id.in_(involved_user_ids),
                        LeaveRequest.status == "APPROVED",
                    )
                )
            ).all()

            seen_all: dict[tuple[uuid.UUID, str], bool] = {}
            for uid, dt, st in all_att_leaves:
                seen_all[(uid, dt)] = st == AttendanceStatus.PAID_LEAVE.value
            for uid, dt, is_p in all_lr_leaves:
                if (uid, dt) not in seen_all:
                    seen_all[(uid, dt)] = bool(is_p)
                elif is_p:
                    seen_all[(uid, dt)] = True

            for (uid, dt), is_p in seen_all.items():
                user_totals[uid]["total"] += 1
                if month_start <= dt <= month_end:
                    user_totals[uid]["month"] += 1
                if is_p:
                    user_totals[uid]["paid"] += 1
                else:
                    user_totals[uid]["unpaid"] += 1

        days_map: dict[str, list[LeaveCalendarUserItem]] = defaultdict(list)
        for (dt, uid), info in by_day_user.items():
            u = info["user"]
            totals = user_totals[uid]
            days_map[dt].append(
                LeaveCalendarUserItem(
                    user_id=uid,
                    full_name=u.full_name,
                    email=u.email,
                    role=u.role.value if hasattr(u.role, "value") else str(u.role),
                    branch=u.branch,
                    department=u.department,
                    is_paid_leave=info["is_paid_leave"],
                    reason=info["reason"],
                    source=info["source"],
                    leave_status=info["leave_status"],
                    total_leaves=totals["total"],
                    month_leaves=totals["month"],
                    paid_leaves_total=totals["paid"],
                    unpaid_leaves_total=totals["unpaid"],
                )
            )

        days_out: list[LeaveCalendarDay] = []
        for dt in sorted(days_map.keys()):
            users_list_day = sorted(days_map[dt], key=lambda x: x.full_name.lower())
            paid_c = sum(1 for x in users_list_day if x.is_paid_leave)
            unpaid_c = len(users_list_day) - paid_c
            pending_c = sum(1 for x in users_list_day if x.leave_status == "PENDING")
            days_out.append(
                LeaveCalendarDay(
                    date=dt,
                    count=len(users_list_day),
                    pending_count=pending_c,
                    paid_count=paid_c,
                    unpaid_count=unpaid_c,
                    users=users_list_day,
                )
            )

        return {"month": target_month, "days": days_out}
