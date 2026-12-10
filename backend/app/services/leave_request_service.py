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
