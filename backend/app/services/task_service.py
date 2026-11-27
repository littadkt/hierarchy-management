import io
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple
import uuid
from fastapi import HTTPException, status
from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

logger = logging.getLogger(__name__)

from app.core.permissions import (
    HierarchyPermissionError,
    is_eligible_approver,
    validate_approver_scope,
    validate_can_assign_task,
    validate_can_edit_or_delete_task,
    validate_status_transition,
)
from app.models.attendance import Attendance, AttendanceStatus
from app.models.task import RecurrencePattern, Task, TaskPriority, TaskStatus
from app.models.task_activity import ActivityAction, TaskActivity
from app.models.task_comment import TaskComment
from app.models.attachment import TaskAttachment
from app.models.subtask import Subtask
from app.models.user import Role, User
from app.schemas.approval import ApprovalAction, ApprovalDecision, SubmitForApproval
from app.schemas.task import TaskCreate, TaskStatusUpdate, TaskUpdate
from app.services.recurrence_service import calculate_next_run_date, parse_days_of_week, should_spawn_recurrence
from app.services.user_service import UserService
from app.core.broadcaster import broadcaster


class TaskService:
    @staticmethod
    async def get_by_id(
        session: AsyncSession,
        task_id: uuid.UUID,
        current_user: Optional[User] = None,
    ) -> Optional[Task]:
        stmt = (
            select(Task)
            .where(Task.id == task_id)
            .options(
                selectinload(Task.created_by),
                selectinload(Task.assigned_to),
                selectinload(Task.approver),
                selectinload(Task.activities).selectinload(TaskActivity.user),
                selectinload(Task.comments).selectinload(TaskComment.user),
                selectinload(Task.subtasks).selectinload(Subtask.assigned_to),
                selectinload(Task.subtasks).selectinload(Subtask.created_by),
                selectinload(Task.subtasks).selectinload(Subtask.attachments).selectinload(TaskAttachment.uploaded_by),
                selectinload(Task.attachments).selectinload(TaskAttachment.uploaded_by),
            )
        )
        result = await session.execute(stmt)
        task = result.scalar_one_or_none()

        if task and current_user:
            TaskService.check_can_view_task(current_user, task)

        return task

    @staticmethod
    def check_can_view_task(current_user: User, task: Task) -> None:
        """
        Visibility checks:
        - Super Admin: all tasks
        - Admin: all tasks except perhaps strictly protected scope, but Admin has wide visibility
        - In-charge: Staff, Team Leader, and own tasks
        - Team Leader: Staff tasks and own tasks
        - Staff: tasks assigned to or created by self
        """
        if current_user.role == Role.SUPER_ADMIN:
            return

        if current_user.role == Role.ADMIN:
            # Super Admin tasks not visible unless assigned to Admin or created by Admin
            if task.created_by.role == Role.SUPER_ADMIN and task.assigned_to_id != current_user.id:
                # Still Admin can view org tasks if subordinate
                pass
            return

        if current_user.role == Role.IN_CHARGE:
            if (
                task.assigned_to_id == current_user.id
                or task.created_by_id == current_user.id
                or task.approver_id == current_user.id
                or (task.assigned_to and task.assigned_to.role in [Role.TEAM_LEADER, Role.STAFF])
            ):
                return
            raise HierarchyPermissionError("You do not have permission to view this task.")

        if current_user.role == Role.TEAM_LEADER:
            if (
                task.assigned_to_id == current_user.id
                or task.created_by_id == current_user.id
                or task.approver_id == current_user.id
                or (task.assigned_to and task.assigned_to.role == Role.STAFF)
            ):
                return
            raise HierarchyPermissionError("You do not have permission to view this task.")

        if current_user.role == Role.STAFF:
            if task.assigned_to_id == current_user.id or task.created_by_id == current_user.id:
                return
            raise HierarchyPermissionError("Staff can only view tasks assigned to or created by them.")

    @staticmethod
    def is_user_on_leave_for_date(
        user: Optional[User],
        target_date: date,
        leave_records: Optional[Set[Tuple[uuid.UUID, str]]] = None,
    ) -> bool:
        """
        Determines if a user is marked on leave on a given target calendar date.
        Checks:
        1. Direct leave status on User:
           - user.is_on_leave is True.
           - If user.leave_date is specified (YYYY-MM-DD): matches if target_date equals that leave date.
           - If user.leave_date is not specified: applies to today's date.
           - If target_date is today's local date and user.is_on_leave is True.
        2. Attendance record with status AttendanceStatus.ON_LEAVE for that user on target_date.
        """
        if not user:
            return False

        target_date_str = target_date.strftime("%Y-%m-%d")
        today_local = datetime.now().astimezone().date()
        today_str = today_local.strftime("%Y-%m-%d")

        # 1. Check Attendance records if provided
        if leave_records and (user.id, target_date_str) in leave_records:
            return True

        # 2. Check user.is_on_leave flag (with strict 1-day leave age rule)
        if user.is_on_leave:
            if user.leave_date:
                clean_ld = user.leave_date.strip()
                if clean_ld == target_date_str:
                    return True
                try:
                    parsed_dt = datetime.strptime(clean_ld, "%Y-%m-%d").date()
                    if parsed_dt == target_date:
                        return True
                except Exception:
                    pass
                # If marked leave_date has already passed, the 1-day age has expired
                if clean_ld < today_str:
                    return False
                if target_date == today_local and clean_ld == today_str:
                    return True
            else:
                if target_date == today_local:
                    return True

        return False

    @staticmethod
    async def create_task(
        session: AsyncSession,
        creator: User,
        task_in: TaskCreate,
    ) -> Task:
        # 1. Fetch assignee
        assignee = await UserService.get_by_id(session, task_in.assigned_to_id)
        if not assignee:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Assignee not found",
            )

        # 2. Check assignment permission
        validate_can_assign_task(creator, assignee)

        # 3. Check approval configuration
        approver = None
        if task_in.requires_approval:
            if not task_in.approver_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="An approver must be designated when 'requires_approval' is enabled.",
                )
            approver = await UserService.get_by_id(session, task_in.approver_id)
            if not approver:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Designated approver not found",
                )
            if not is_eligible_approver(assignee.role, approver.role):
                raise HierarchyPermissionError(
                    f"Selected approver '{approver.full_name}' ({approver.role.value}) must be higher in "
                    f"the hierarchy than the assignee '{assignee.full_name}' ({assignee.role.value})."
                )
            validate_approver_scope(assignee, approver)

        # 4. Check recurrence configuration
        next_run = None
        effective_due_date = task_in.due_date
        days_str = None
        if task_in.recurrence_days_of_week is not None:
            days_str = (
                ",".join(str(d) for d in task_in.recurrence_days_of_week)
                if task_in.recurrence_days_of_week
                else None
            )
        elif task_in.recurrence_day_of_week is not None:
            days_str = str(task_in.recurrence_day_of_week)

        if task_in.is_recurring and task_in.recurrence_pattern != RecurrencePattern.NONE:
            base_date = task_in.due_date or datetime.now(timezone.utc)
            if not effective_due_date:
                effective_due_date = base_date
            next_run = calculate_next_run_date(
                pattern=task_in.recurrence_pattern,
                interval=task_in.recurrence_interval,
                base_date=base_date,
                day_of_week=task_in.recurrence_day_of_week,
                day_of_month=task_in.recurrence_day_of_month,
                days_of_week=task_in.recurrence_days_of_week or days_str,
            )

            # If assignee is marked on leave on effective_due_date, advance to next non-leave recurrence date
            local_tz = datetime.now().astimezone().tzinfo
            check_date = (effective_due_date or base_date).astimezone(local_tz).date()
            if TaskService.is_user_on_leave_for_date(assignee, check_date):
                max_adv = 30
                while next_run and max_adv > 0:
                    cand_date = next_run.astimezone(local_tz).date()
                    if not TaskService.is_user_on_leave_for_date(assignee, cand_date):
                        effective_due_date = next_run
                        next_run = calculate_next_run_date(
                            pattern=task_in.recurrence_pattern,
                            interval=task_in.recurrence_interval,
                            base_date=next_run,
                            day_of_week=task_in.recurrence_day_of_week,
                            day_of_month=task_in.recurrence_day_of_month,
                            days_of_week=task_in.recurrence_days_of_week or days_str,
                        )
                        break
                    next_run = calculate_next_run_date(
                        pattern=task_in.recurrence_pattern,
                        interval=task_in.recurrence_interval,
                        base_date=next_run,
                        day_of_week=task_in.recurrence_day_of_week,
                        day_of_month=task_in.recurrence_day_of_month,
                        days_of_week=task_in.recurrence_days_of_week or days_str,
                    )
                    max_adv -= 1

        task = Task(
            title=task_in.title,
            description=task_in.description,
            priority=task_in.priority,
            status=TaskStatus.PENDING,
            due_date=effective_due_date,
            created_by_id=creator.id,
            assigned_to_id=assignee.id,
            requires_approval=task_in.requires_approval,
            approver_id=task_in.approver_id if task_in.requires_approval else None,
            is_recurring=task_in.is_recurring,
            recurrence_pattern=task_in.recurrence_pattern,
            recurrence_interval=task_in.recurrence_interval,
            recurrence_day_of_week=task_in.recurrence_day_of_week,
            recurrence_days_of_week=days_str,
            recurrence_day_of_month=task_in.recurrence_day_of_month,
            recurrence_end_date=task_in.recurrence_end_date,
            next_run_date=next_run,
        )
        session.add(task)
        await session.flush()

        # Add initial subtasks if provided
        if task_in.subtasks:
            for st_in in task_in.subtasks:
                sub = Subtask(
                    task_id=task.id,
                    title=st_in.title.strip(),
                    description=st_in.description.strip() if st_in.description else None,
                    due_date=st_in.due_date or task.due_date,
                    assigned_to_id=st_in.assigned_to_id or task.assigned_to_id,
                    created_by_id=creator.id,
                    is_completed=False,
                )
                session.add(sub)
            await session.flush()

        # Log creation activity
        activity = TaskActivity(
            task_id=task.id,
            user_id=creator.id,
            action=ActivityAction.CREATED,
            details=f"Task created and assigned to {assignee.full_name} ({assignee.role.value}).",
        )
        session.add(activity)

        await session.commit()

        if task.is_recurring:
            try:
                await TaskService.spawn_due_recurring_tasks(session)
            except Exception:
                pass

        created_task = await TaskService.get_by_id(session, task.id)
        await broadcaster.broadcast("TASK_CREATED", {
            "task_id": str(task.id),
            "created_by_id": str(task.created_by_id) if task.created_by_id else None,
            "assigned_to_id": str(task.assigned_to_id) if task.assigned_to_id else None,
            "status": str(task.status.value if hasattr(task.status, "value") else task.status),
        })

        # Send notification to assignee if assigned to someone else
        if task.assigned_to_id and task.assigned_to_id != creator.id:
            try:
                from app.services.notification_service import NotificationService
                await NotificationService.create(
                    session=session,
                    user_id=task.assigned_to_id,
                    title="New Task Assigned",
                    message=f"{creator.full_name} assigned you a new task: '{task.title}'",
                    notification_type="TASK_ASSIGNED",
                    link="/tasks",
                )
            except Exception as ex:
                logger.warning(f"Failed to send task assignment notification: {ex}")

        return created_task

    @staticmethod
    async def list_tasks(
        session: AsyncSession,
        current_user: User,
        status_filter: Optional[TaskStatus] = None,
        priority_filter: Optional[TaskPriority] = None,
        assigned_to_id: Optional[uuid.UUID] = None,
        created_by_id: Optional[uuid.UUID] = None,
        is_recurring: Optional[bool] = None,
        requires_approval: Optional[bool] = None,
        search: Optional[str] = None,
        due_date_scope: Optional[str] = None,
        user_scope: Optional[str] = None,
        skip: int = 0,
        limit: int = 50,
    ) -> Tuple[List[Task], int]:
        # Ensure due recurring tasks for today are spawned and premature future ones cleaned
        try:
            await TaskService.spawn_due_recurring_tasks(session)
        except Exception:
            pass

        stmt = select(Task).options(
            selectinload(Task.created_by),
            selectinload(Task.assigned_to),
            selectinload(Task.approver),
            selectinload(Task.subtasks),
            selectinload(Task.attachments),
        )

        # Role-based visibility scoping
        if current_user.role == Role.STAFF:
            stmt = stmt.where(
                or_(
                    Task.assigned_to_id == current_user.id,
                    Task.created_by_id == current_user.id,
                )
            )
        elif current_user.role == Role.TEAM_LEADER:
            # Can see own tasks, tasks created by them, tasks assigned to them, tasks where they are approver,
            # and tasks assigned to staff under their department
            tl_dept = (current_user.department or "").strip()
            tl_branch = (current_user.branch or "").strip()
            staff_ids_stmt = select(User.id).where(User.role == Role.STAFF)
            if tl_dept:
                staff_ids_stmt = staff_ids_stmt.where(
                    or_(
                        func.lower(func.trim(User.department)) == tl_dept.lower(),
                        User.reports_to_id == current_user.id,
                    )
                )
                if tl_branch:
                    staff_ids_stmt = staff_ids_stmt.where(
                        or_(
                            User.branch == None,
                            func.lower(func.trim(User.branch)) == tl_branch.lower(),
                            User.reports_to_id == current_user.id,
                        )
                    )
            else:
                staff_ids_stmt = staff_ids_stmt.where(User.reports_to_id == current_user.id)

            stmt = stmt.where(
                or_(
                    Task.assigned_to_id == current_user.id,
                    Task.created_by_id == current_user.id,
                    Task.approver_id == current_user.id,
                    Task.assigned_to_id.in_(staff_ids_stmt),
                )
            )
        elif current_user.role == Role.IN_CHARGE:
            # Subordinates (Team Leader, Staff under Team Leaders, and Staff in department) and own
            ic_dept = (current_user.department or "").strip()
            ic_branch = (current_user.branch or "").strip()
            tl_ids_stmt = select(User.id).where(User.role == Role.TEAM_LEADER, User.reports_to_id == current_user.id)
            sub_ids_stmt = select(User.id).where(User.role.in_([Role.TEAM_LEADER, Role.STAFF]))
            if ic_dept:
                sub_ids_stmt = sub_ids_stmt.where(
                    or_(
                        func.lower(func.trim(User.department)) == ic_dept.lower(),
                        User.reports_to_id == current_user.id,
                        User.reports_to_id.in_(tl_ids_stmt),
                    )
                )
                if ic_branch:
                    sub_ids_stmt = sub_ids_stmt.where(
                        or_(
                            User.branch == None,
                            func.lower(func.trim(User.branch)) == ic_branch.lower(),
                            User.reports_to_id == current_user.id,
                            User.reports_to_id.in_(tl_ids_stmt),
                        )
                    )
            else:
                sub_ids_stmt = sub_ids_stmt.where(
                    or_(
                        User.reports_to_id == current_user.id,
                        User.reports_to_id.in_(tl_ids_stmt),
                    )
                )

            stmt = stmt.where(
                or_(
                    Task.assigned_to_id == current_user.id,
                    Task.created_by_id == current_user.id,
                    Task.approver_id == current_user.id,
                    Task.assigned_to_id.in_(sub_ids_stmt),
                )
            )
        elif current_user.role == Role.ADMIN:
            admin_branch = (current_user.branch or "").strip()
            if admin_branch:
                branch_user_ids_stmt = select(User.id).where(
                    func.lower(func.trim(User.branch)) == admin_branch.lower()
                )
                stmt = stmt.where(
                    or_(
                        Task.assigned_to_id == current_user.id,
                        Task.created_by_id == current_user.id,
                        Task.approver_id == current_user.id,
                        Task.assigned_to_id.in_(branch_user_ids_stmt),
                    )
                )
        # Super Admin has broad query access

        # Apply user filters
        if status_filter:
            stmt = stmt.where(Task.status == status_filter)
        if priority_filter:
            stmt = stmt.where(Task.priority == priority_filter)
        if assigned_to_id:
            stmt = stmt.where(Task.assigned_to_id == assigned_to_id)
        if created_by_id:
            stmt = stmt.where(Task.created_by_id == created_by_id)
        if is_recurring is not None:
            stmt = stmt.where(Task.is_recurring == is_recurring)
        if requires_approval is not None:
            stmt = stmt.where(Task.requires_approval == requires_approval)
        if search:
            search_term = f"%{search}%"
            stmt = stmt.where(
                or_(
                    Task.title.ilike(search_term),
                    Task.description.ilike(search_term),
                )
            )

        # Due Date Scoping (calculated using local server timezone)
        local_now = datetime.now().astimezone()
        start_of_today = datetime(local_now.year, local_now.month, local_now.day, 0, 0, 0, tzinfo=local_now.tzinfo)
        end_of_today = datetime(local_now.year, local_now.month, local_now.day, 23, 59, 59, 999999, tzinfo=local_now.tzinfo)

        is_today = or_(
            and_(Task.due_date >= start_of_today, Task.due_date <= end_of_today),
            and_(Task.due_date == None, Task.created_at >= start_of_today, Task.created_at <= end_of_today),
        )
        is_overdue = or_(
            and_(
                Task.due_date < start_of_today,
                Task.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]),
            ),
            and_(
                Task.due_date == None,
                Task.created_at < start_of_today,
                Task.status.notin_([TaskStatus.COMPLETED, TaskStatus.CANCELLED]),
            ),
        )

        if due_date_scope == "today":
            stmt = stmt.where(is_today)
        elif due_date_scope == "overdue":
            stmt = stmt.where(is_overdue)
        elif due_date_scope == "upcoming":
            stmt = stmt.where(Task.due_date > end_of_today)

        # User / Team Scope Filtering (e.g. 'me', 'subordinates')
        if user_scope == "me":
            stmt = stmt.where(Task.assigned_to_id == current_user.id)
        elif user_scope == "subordinates":
            if current_user.role == Role.STAFF:
                # Staff has no subordinates
                stmt = stmt.where(False)
            elif current_user.role == Role.TEAM_LEADER:
                stmt = stmt.where(Task.assigned_to_id.in_(staff_ids_stmt))
            elif current_user.role == Role.IN_CHARGE:
                stmt = stmt.where(Task.assigned_to_id.in_(sub_ids_stmt))
            elif current_user.role == Role.ADMIN:
                admin_branch = (current_user.branch or "").strip()
                admin_sub_stmt = select(User.id).where(User.role.in_([Role.IN_CHARGE, Role.TEAM_LEADER, Role.STAFF]))
                if admin_branch:
                    admin_sub_stmt = admin_sub_stmt.where(
                        or_(
                            func.lower(func.trim(User.branch)) == admin_branch.lower(),
                            User.reports_to_id == current_user.id,
                        )
                    )
                stmt = stmt.where(Task.assigned_to_id.in_(admin_sub_stmt))
            elif current_user.role == Role.SUPER_ADMIN:
                stmt = stmt.where(Task.assigned_to_id != current_user.id)

        # Count query
        count_stmt = select(func.count()).select_from(stmt.subquery())
        total_count = (await session.execute(count_stmt)).scalar() or 0

        # Pagination & sorting
        stmt = stmt.order_by(Task.order_index.asc(), desc(Task.created_at)).offset(skip).limit(limit)
        result = await session.execute(stmt)
        tasks = result.scalars().all()

        return tasks, total_count

    @staticmethod
    async def get_performance_stats(
        session: AsyncSession,
        current_user: User,
        user_id: Optional[uuid.UUID] = None,
        branch: Optional[str] = None,
        department: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Calculate comprehensive task and subtask performance metrics scoped by hierarchy.
        """
        # Ensure recurring tasks are spawned
        try:
            await TaskService.spawn_due_recurring_tasks(session)
        except Exception:
            pass

        stmt = (
            select(Task)
            .options(
                selectinload(Task.subtasks),
                selectinload(Task.assigned_to),
            )
        )

        scope_label = "organization"

        # Apply hierarchical scoping
        if current_user.role == Role.STAFF:
            scope_label = "personal"
            stmt = stmt.where(
                or_(
                    Task.assigned_to_id == current_user.id,
                    Task.created_by_id == current_user.id,
                )
            )
        elif current_user.role == Role.TEAM_LEADER:
            scope_label = "team"
            tl_dept = (current_user.department or "").strip()
            tl_branch = (current_user.branch or "").strip()
            staff_ids_stmt = select(User.id).where(User.role == Role.STAFF)
            if tl_dept:
                staff_ids_stmt = staff_ids_stmt.where(
                    or_(
                        func.lower(func.trim(User.department)) == tl_dept.lower(),
                        User.reports_to_id == current_user.id,
                    )
                )
                if tl_branch:
                    staff_ids_stmt = staff_ids_stmt.where(
                        or_(
                            User.branch == None,
                            func.lower(func.trim(User.branch)) == tl_branch.lower(),
                            User.reports_to_id == current_user.id,
                        )
                    )
            else:
                staff_ids_stmt = staff_ids_stmt.where(User.reports_to_id == current_user.id)

            stmt = stmt.where(
                or_(
                    Task.assigned_to_id == current_user.id,
                    Task.created_by_id == current_user.id,
                    Task.approver_id == current_user.id,
                    Task.assigned_to_id.in_(staff_ids_stmt),
                )
            )
        elif current_user.role == Role.IN_CHARGE:
            scope_label = "department"
            ic_dept = (current_user.department or "").strip()
            ic_branch = (current_user.branch or "").strip()
            tl_ids_stmt = select(User.id).where(User.role == Role.TEAM_LEADER, User.reports_to_id == current_user.id)
            sub_ids_stmt = select(User.id).where(User.role.in_([Role.TEAM_LEADER, Role.STAFF]))
            if ic_dept:
                sub_ids_stmt = sub_ids_stmt.where(
                    or_(
                        func.lower(func.trim(User.department)) == ic_dept.lower(),
                        User.reports_to_id == current_user.id,
                        User.reports_to_id.in_(tl_ids_stmt),
                    )
                )
                if ic_branch:
                    sub_ids_stmt = sub_ids_stmt.where(
                        or_(
                            User.branch == None,
                            func.lower(func.trim(User.branch)) == ic_branch.lower(),
                            User.reports_to_id == current_user.id,
                            User.reports_to_id.in_(tl_ids_stmt),
                        )
                    )
            else:
                sub_ids_stmt = sub_ids_stmt.where(
                    or_(
                        User.reports_to_id == current_user.id,
                        User.reports_to_id.in_(tl_ids_stmt),
                    )
                )

            stmt = stmt.where(
                or_(
                    Task.assigned_to_id == current_user.id,
                    Task.created_by_id == current_user.id,
                    Task.approver_id == current_user.id,
                    Task.assigned_to_id.in_(sub_ids_stmt),
                )
            )
        elif current_user.role == Role.ADMIN:
            scope_label = "organization"
            admin_branch = (current_user.branch or "").strip()
            if admin_branch:
                scope_label = "branch"
                branch_user_ids_stmt = select(User.id).where(
                    func.lower(func.trim(User.branch)) == admin_branch.lower()
                )
                stmt = stmt.where(
                    or_(
                        Task.assigned_to_id == current_user.id,
                        Task.assigned_to_id.in_(branch_user_ids_stmt),
                    )
                )

        # Apply specific filters if requested
        target_user = None
        if user_id:
            target_user = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
            if target_user:
                scope_label = f"User: {target_user.full_name}"
            stmt = stmt.where(Task.assigned_to_id == user_id)
        if branch:
            stmt = stmt.where(Task.assigned_to.has(func.lower(func.trim(User.branch)) == branch.strip().lower()))
        if department:
            stmt = stmt.where(Task.assigned_to.has(func.lower(func.trim(User.department)) == department.strip().lower()))

        if start_date:
            try:
                s_d = datetime.strptime(start_date.strip(), "%Y-%m-%d")
                s_dt = datetime(s_d.year, s_d.month, s_d.day, 0, 0, 0, tzinfo=timezone.utc)
                stmt = stmt.where(
                    or_(
                        Task.due_date >= s_dt,
                        and_(Task.due_date == None, Task.created_at >= s_dt),
                    )
                )
            except Exception as e:
                logger.warning(f"Invalid start_date '{start_date}': {e}")

        if end_date:
            try:
                e_d = datetime.strptime(end_date.strip(), "%Y-%m-%d")
                e_dt = datetime(e_d.year, e_d.month, e_d.day, 23, 59, 59, 999999, tzinfo=timezone.utc)
                stmt = stmt.where(
                    or_(
                        Task.due_date <= e_dt,
                        and_(Task.due_date == None, Task.created_at <= e_dt),
                    )
                )
            except Exception as e:
                logger.warning(f"Invalid end_date '{end_date}': {e}")

        res = await session.execute(stmt)
        tasks = list(res.scalars().all())

        now = datetime.now(timezone.utc)

        total_tasks = len(tasks)
        completed_tasks = sum(1 for t in tasks if t.status == TaskStatus.COMPLETED)
        in_progress_tasks = sum(1 for t in tasks if t.status == TaskStatus.IN_PROGRESS)
        pending_tasks = sum(1 for t in tasks if t.status == TaskStatus.PENDING)
        pending_approval_tasks = sum(1 for t in tasks if t.status == TaskStatus.PENDING_APPROVAL)
        cancelled_tasks = sum(1 for t in tasks if t.status == TaskStatus.CANCELLED)

        overdue_tasks = sum(
            1 for t in tasks
            if t.due_date and t.due_date < now and t.status not in [TaskStatus.COMPLETED, TaskStatus.CANCELLED]
        )
        on_time_completed_tasks = sum(
            1 for t in tasks
            if t.status == TaskStatus.COMPLETED and (not t.due_date or not t.completed_at or t.completed_at <= t.due_date)
        )

        active_tasks = total_tasks - cancelled_tasks
        task_completion_rate = round((completed_tasks / active_tasks * 100), 1) if active_tasks > 0 else 0.0
        on_time_rate = round((on_time_completed_tasks / completed_tasks * 100), 1) if completed_tasks > 0 else (100.0 if completed_tasks == 0 and overdue_tasks == 0 else 0.0)

        # Subtasks across all tasks
        all_subtasks: List[Subtask] = []
        for t in tasks:
            if t.subtasks:
                all_subtasks.extend(t.subtasks)

        total_subtasks = len(all_subtasks)
        completed_subtasks = sum(1 for s in all_subtasks if s.is_completed)
        pending_subtasks = total_subtasks - completed_subtasks
        subtask_completion_rate = round((completed_subtasks / total_subtasks * 100), 1) if total_subtasks > 0 else (100.0 if completed_tasks > 0 else 0.0)
        avg_subtasks_per_task = round(total_subtasks / total_tasks, 1) if total_tasks > 0 else 0.0

        # Overall composite score combining tasks and subtasks
        if active_tasks > 0 and total_subtasks > 0:
            overall_performance_score = round(0.5 * task_completion_rate + 0.5 * subtask_completion_rate, 1)
        elif active_tasks > 0:
            overall_performance_score = task_completion_rate
        elif total_subtasks > 0:
            overall_performance_score = subtask_completion_rate
        else:
            overall_performance_score = 0.0

        # Team performance breakdown
        user_map: Dict[uuid.UUID, Dict[str, Any]] = {}
        for t in tasks:
            assignee = t.assigned_to
            if not assignee:
                continue
            uid = assignee.id
            if uid not in user_map:
                user_map[uid] = {
                    "user_id": str(assignee.id),
                    "full_name": assignee.full_name,
                    "role": assignee.role.value if hasattr(assignee.role, "value") else str(assignee.role),
                    "branch": assignee.branch,
                    "department": assignee.department,
                    "tasks_assigned": 0,
                    "tasks_completed": 0,
                    "tasks_in_progress": 0,
                    "tasks_pending": 0,
                    "tasks_overdue": 0,
                    "tasks_cancelled": 0,
                    "subtasks_total": 0,
                    "subtasks_completed": 0,
                }
            u = user_map[uid]
            u["tasks_assigned"] += 1
            if t.status == TaskStatus.COMPLETED:
                u["tasks_completed"] += 1
            elif t.status == TaskStatus.IN_PROGRESS:
                u["tasks_in_progress"] += 1
            elif t.status == TaskStatus.PENDING:
                u["tasks_pending"] += 1
            elif t.status == TaskStatus.CANCELLED:
                u["tasks_cancelled"] += 1

            if t.due_date and t.due_date < now and t.status not in [TaskStatus.COMPLETED, TaskStatus.CANCELLED]:
                u["tasks_overdue"] += 1

            if t.subtasks:
                for st in t.subtasks:
                    u["subtasks_total"] += 1
                    if st.is_completed:
                        u["subtasks_completed"] += 1

        if target_user and target_user.id not in user_map:
            user_map[target_user.id] = {
                "user_id": str(target_user.id),
                "full_name": target_user.full_name,
                "role": target_user.role.value if hasattr(target_user.role, "value") else str(target_user.role),
                "branch": target_user.branch,
                "department": target_user.department,
                "tasks_assigned": 0,
                "tasks_completed": 0,
                "tasks_in_progress": 0,
                "tasks_pending": 0,
                "tasks_overdue": 0,
                "tasks_cancelled": 0,
                "subtasks_total": 0,
                "subtasks_completed": 0,
            }

        team_performance = []
        for entry in user_map.values():
            u_act = entry["tasks_assigned"] - entry["tasks_cancelled"]
            u_t_rate = round((entry["tasks_completed"] / u_act * 100), 1) if u_act > 0 else 0.0
            u_st_rate = round((entry["subtasks_completed"] / entry["subtasks_total"] * 100), 1) if entry["subtasks_total"] > 0 else (100.0 if entry["tasks_completed"] > 0 else 0.0)

            if u_act > 0 and entry["subtasks_total"] > 0:
                u_score = round(0.5 * u_t_rate + 0.5 * u_st_rate, 1)
            elif u_act > 0:
                u_score = u_t_rate
            elif entry["subtasks_total"] > 0:
                u_score = u_st_rate
            else:
                u_score = 0.0

            team_performance.append({
                "user_id": entry["user_id"],
                "full_name": entry["full_name"],
                "role": entry["role"],
                "branch": entry["branch"],
                "department": entry["department"],
                "tasks_assigned": entry["tasks_assigned"],
                "tasks_completed": entry["tasks_completed"],
                "tasks_in_progress": entry["tasks_in_progress"],
                "tasks_pending": entry["tasks_pending"],
                "tasks_overdue": entry["tasks_overdue"],
                "task_completion_rate": u_t_rate,
                "subtasks_total": entry["subtasks_total"],
                "subtasks_completed": entry["subtasks_completed"],
                "subtask_completion_rate": u_st_rate,
                "overall_performance_score": u_score,
            })

        team_performance.sort(key=lambda x: (x["overall_performance_score"], x["tasks_completed"]), reverse=True)

        return {
            "scope": scope_label,
            "start_date": start_date,
            "end_date": end_date,
            "overall_performance_score": overall_performance_score,
            "task_metrics": {
                "total_tasks": total_tasks,
                "completed_tasks": completed_tasks,
                "in_progress_tasks": in_progress_tasks,
                "pending_tasks": pending_tasks,
                "pending_approval_tasks": pending_approval_tasks,
                "cancelled_tasks": cancelled_tasks,
                "overdue_tasks": overdue_tasks,
                "on_time_completed_tasks": on_time_completed_tasks,
                "task_completion_rate": task_completion_rate,
                "on_time_rate": on_time_rate,
            },
            "subtask_metrics": {
                "total_subtasks": total_subtasks,
                "completed_subtasks": completed_subtasks,
                "pending_subtasks": pending_subtasks,
                "subtask_completion_rate": subtask_completion_rate,
                "avg_subtasks_per_task": avg_subtasks_per_task,
            },
            "team_performance": team_performance,
        }

    @staticmethod
    async def export_performance_report_excel(
        session: AsyncSession,
        current_user: User,
        user_id: Optional[uuid.UUID] = None,
        branch: Optional[str] = None,
        department: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> bytes:
        """
        Generates a professionally styled 2-sheet Excel report:
        Sheet 1: Performance Summary & Team Breakdown
        Sheet 2: Granular Task Milestones & Subtask Checklist Details
        """
        stats = await TaskService.get_performance_stats(
            session=session,
            current_user=current_user,
            user_id=user_id,
            branch=branch,
            department=department,
            start_date=start_date,
            end_date=end_date,
        )

        # Build query for matching tasks in scope to display detailed breakdown in Sheet 2
        stmt = (
            select(Task)
            .options(
                selectinload(Task.subtasks),
                selectinload(Task.assigned_to),
                selectinload(Task.created_by),
                selectinload(Task.approver),
            )
        )

        if current_user.role == Role.STAFF:
            stmt = stmt.where(
                or_(
                    Task.assigned_to_id == current_user.id,
                    Task.created_by_id == current_user.id,
                )
            )
        elif current_user.role == Role.TEAM_LEADER:
            tl_dept = (current_user.department or "").strip()
            tl_branch = (current_user.branch or "").strip()
            staff_ids_stmt = select(User.id).where(User.role == Role.STAFF)
            if tl_dept:
                staff_ids_stmt = staff_ids_stmt.where(
                    or_(
                        func.lower(func.trim(User.department)) == tl_dept.lower(),
                        User.reports_to_id == current_user.id,
                    )
                )
                if tl_branch:
                    staff_ids_stmt = staff_ids_stmt.where(
                        or_(
                            User.branch == None,
                            func.lower(func.trim(User.branch)) == tl_branch.lower(),
                            User.reports_to_id == current_user.id,
                        )
                    )
            else:
                staff_ids_stmt = staff_ids_stmt.where(User.reports_to_id == current_user.id)
            stmt = stmt.where(
                or_(
                    Task.assigned_to_id == current_user.id,
                    Task.created_by_id == current_user.id,
                    Task.approver_id == current_user.id,
                    Task.assigned_to_id.in_(staff_ids_stmt),
                )
            )
        elif current_user.role == Role.IN_CHARGE:
            ic_dept = (current_user.department or "").strip()
            ic_branch = (current_user.branch or "").strip()
            tl_ids_stmt = select(User.id).where(User.role == Role.TEAM_LEADER, User.reports_to_id == current_user.id)
            sub_ids_stmt = select(User.id).where(User.role.in_([Role.TEAM_LEADER, Role.STAFF]))
            if ic_dept:
                sub_ids_stmt = sub_ids_stmt.where(
                    or_(
                        func.lower(func.trim(User.department)) == ic_dept.lower(),
                        User.reports_to_id == current_user.id,
                        User.reports_to_id.in_(tl_ids_stmt),
                    )
                )
                if ic_branch:
                    sub_ids_stmt = sub_ids_stmt.where(
                        or_(
                            User.branch == None,
                            func.lower(func.trim(User.branch)) == ic_branch.lower(),
                            User.reports_to_id == current_user.id,
                            User.reports_to_id.in_(tl_ids_stmt),
                        )
                    )
            else:
                sub_ids_stmt = sub_ids_stmt.where(
                    or_(
                        User.reports_to_id == current_user.id,
                        User.reports_to_id.in_(tl_ids_stmt),
                    )
                )
            stmt = stmt.where(
                or_(
                    Task.assigned_to_id == current_user.id,
                    Task.created_by_id == current_user.id,
                    Task.approver_id == current_user.id,
                    Task.assigned_to_id.in_(sub_ids_stmt),
                )
            )

        if user_id:
            stmt = stmt.where(Task.assigned_to_id == user_id)
        if branch:
            stmt = stmt.where(Task.assigned_to.has(func.lower(func.trim(User.branch)) == branch.strip().lower()))
        if department:
            stmt = stmt.where(Task.assigned_to.has(func.lower(func.trim(User.department)) == department.strip().lower()))

        if start_date:
            try:
                s_d = datetime.strptime(start_date.strip(), "%Y-%m-%d")
                s_dt = datetime(s_d.year, s_d.month, s_d.day, 0, 0, 0, tzinfo=timezone.utc)
                stmt = stmt.where(
                    or_(
                        Task.due_date >= s_dt,
                        and_(Task.due_date == None, Task.created_at >= s_dt),
                    )
                )
            except Exception:
                pass

        if end_date:
            try:
                e_d = datetime.strptime(end_date.strip(), "%Y-%m-%d")
                e_dt = datetime(e_d.year, e_d.month, e_d.day, 23, 59, 59, 999999, tzinfo=timezone.utc)
                stmt = stmt.where(
                    or_(
                        Task.due_date <= e_dt,
                        and_(Task.due_date == None, Task.created_at <= e_dt),
                    )
                )
            except Exception:
                pass

        stmt = stmt.order_by(desc(Task.created_at)).limit(3000)
        tasks_res = await session.execute(stmt)
        detailed_tasks = list(tasks_res.scalars().all())

        wb = Workbook()

        # Styles
        header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        title_font = Font(name="Calibri", size=14, bold=True, color="1E1B4B")
        sub_font = Font(name="Calibri", size=10, bold=False, color="64748B")
        bold_font = Font(name="Calibri", size=11, bold=True)
        indigo_fill = PatternFill(start_color="4F46E5", end_color="4F46E5", fill_type="solid")
        center_align = Alignment(horizontal="center", vertical="center")
        left_align = Alignment(horizontal="left", vertical="center")
        thin_border = Border(
            left=Side(style="thin", color="E2E8F0"),
            right=Side(style="thin", color="E2E8F0"),
            top=Side(style="thin", color="E2E8F0"),
            bottom=Side(style="thin", color="E2E8F0"),
        )

        # -------------------------------------------------------------
        # SHEET 1: Summary & Team Breakdown
        # -------------------------------------------------------------
        ws_sum = wb.active
        ws_sum.title = "Performance Overview"

        # Report Header
        ws_sum.append(["Task & Subtask Performance Analytics Report"])
        ws_sum.cell(row=1, column=1).font = title_font

        date_range_label = f"Period: {start_date or 'All Time'} to {end_date or 'Present'}"
        scope_display = f"Scope: {stats['scope'].upper()}"
        generated_info = f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')} by {current_user.full_name} ({current_user.role.value if hasattr(current_user.role, 'value') else current_user.role})"
        ws_sum.append([f"{date_range_label}  |  {scope_display}  |  {generated_info}"])
        ws_sum.cell(row=2, column=1).font = sub_font
        ws_sum.append([])  # blank row

        # KPI Metrics Table
        ws_sum.append(["KEY PERFORMANCE INDICATORS (KPIs)", "METRIC VALUE", "DESCRIPTION / CONTEXT"])
        kpi_header_row = ws_sum.max_row
        for col_idx in range(1, 4):
            c = ws_sum.cell(row=kpi_header_row, column=col_idx)
            c.font = header_font
            c.fill = indigo_fill
            c.alignment = center_align

        kpi_data = [
            ("Overall Composite Performance Score", f"{stats['overall_performance_score']}%", "Composite 50% task milestones + 50% subtask checklists"),
            ("Total Tasks in Scope", stats["task_metrics"]["total_tasks"], "Primary tasks assigned in scope"),
            ("Completed Tasks", stats["task_metrics"]["completed_tasks"], "Milestones marked completed"),
            ("Task Completion Rate", f"{stats['task_metrics']['task_completion_rate']}%", "Ratio of completed tasks to active tasks"),
            ("In-Progress Tasks", stats["task_metrics"]["in_progress_tasks"], "Tasks currently active and being worked on"),
            ("Pending Tasks", stats["task_metrics"]["pending_tasks"] + stats["task_metrics"]["pending_approval_tasks"], "Tasks pending execution or managerial approval"),
            ("Overdue Tasks", stats["task_metrics"]["overdue_tasks"], "Uncompleted tasks past their due date"),
            ("On-Time Completed Tasks", stats["task_metrics"]["on_time_completed_tasks"], "Tasks completed on or before due date"),
            ("On-Time Delivery Rate", f"{stats['task_metrics']['on_time_rate']}%", "Punctuality health of completed deliverables"),
            ("Total Subtask Checklists", stats["subtask_metrics"]["total_subtasks"], "Actionable subtask checklist items"),
            ("Completed Subtasks", stats["subtask_metrics"]["completed_subtasks"], "Subtask checklist items checked off"),
            ("Subtask Checklist Completion Rate", f"{stats['subtask_metrics']['subtask_completion_rate']}%", "Checklist completion efficiency"),
            ("Average Subtasks per Task", stats["subtask_metrics"]["avg_subtasks_per_task"], "Task decomposition granularity"),
        ]

        for item, val, desc_txt in kpi_data:
            ws_sum.append([item, val, desc_txt])
            curr_r = ws_sum.max_row
            ws_sum.cell(row=curr_r, column=1).alignment = left_align
            ws_sum.cell(row=curr_r, column=1).font = bold_font
            ws_sum.cell(row=curr_r, column=2).alignment = center_align
            ws_sum.cell(row=curr_r, column=2).font = bold_font
            ws_sum.cell(row=curr_r, column=3).alignment = left_align
            for c_idx in range(1, 4):
                ws_sum.cell(row=curr_r, column=c_idx).border = thin_border

        ws_sum.append([])  # blank row

        # Team Member Performance Breakdown
        ws_sum.append(["TEAM MEMBER PERFORMANCE BREAKDOWN"])
        ws_sum.cell(row=ws_sum.max_row, column=1).font = Font(name="Calibri", size=12, bold=True, color="1E1B4B")

        member_headers = [
            "Team Member",
            "Role",
            "Branch",
            "Department",
            "Composite Score",
            "Tasks Assigned",
            "Tasks Completed",
            "Task Rate",
            "In Progress",
            "Pending",
            "Overdue",
            "Subtasks Total",
            "Subtasks Completed",
            "Subtask Rate",
        ]
        ws_sum.append(member_headers)
        member_hdr_row = ws_sum.max_row
        for col_idx in range(1, len(member_headers) + 1):
            c = ws_sum.cell(row=member_hdr_row, column=col_idx)
            c.font = header_font
            c.fill = indigo_fill
            c.alignment = center_align

        for m in stats["team_performance"]:
            m_row = [
                m["full_name"],
                m["role"].replace("_", " "),
                m["branch"] or "—",
                m["department"] or "—",
                f"{m['overall_performance_score']}%",
                m["tasks_assigned"],
                m["tasks_completed"],
                f"{m['task_completion_rate']}%",
                m["tasks_in_progress"],
                m["tasks_pending"],
                m["tasks_overdue"],
                m["subtasks_total"],
                m["subtasks_completed"],
                f"{m['subtask_completion_rate']}%",
            ]
            ws_sum.append(m_row)
            curr_r = ws_sum.max_row
            for c_idx in range(1, len(m_row) + 1):
                cell = ws_sum.cell(row=curr_r, column=c_idx)
                cell.border = thin_border
                cell.alignment = center_align if c_idx >= 5 else left_align

        for col in ws_sum.columns:
            max_len = max(len(str(cell.value or "")) for cell in col)
            col_letter = col[0].column_letter
            ws_sum.column_dimensions[col_letter].width = max(max_len + 3, 12)

        # -------------------------------------------------------------
        # SHEET 2: Task Milestones & Checklist Details
        # -------------------------------------------------------------
        ws_tasks = wb.create_sheet(title="Task & Checklist Log")

        task_headers = [
            "Task Title",
            "Assignee Name",
            "Role",
            "Branch",
            "Department",
            "Created By",
            "Priority",
            "Status",
            "Due Date",
            "Completed At",
            "Delivery Health",
            "Subtasks Total",
            "Subtasks Checked",
            "Checklist %",
            "Approval Required",
            "Recurring",
        ]
        ws_tasks.append(task_headers)
        for col_idx in range(1, len(task_headers) + 1):
            c = ws_tasks.cell(row=1, column=col_idx)
            c.font = header_font
            c.fill = indigo_fill
            c.alignment = center_align

        now_utc = datetime.now(timezone.utc)
        for t in detailed_tasks:
            assignee = t.assigned_to
            u_name = assignee.full_name if assignee else "—"
            u_role = assignee.role.value if assignee and hasattr(assignee.role, "value") else (str(assignee.role) if assignee else "—")
            u_branch = assignee.branch if assignee and assignee.branch else "—"
            u_dept = assignee.department if assignee and assignee.department else "—"
            creator_name = t.created_by.full_name if t.created_by else "—"
            due_str = t.due_date.strftime("%Y-%m-%d %I:%M %p") if t.due_date else "—"
            comp_str = t.completed_at.strftime("%Y-%m-%d %I:%M %p") if t.completed_at else "—"

            if t.status == TaskStatus.COMPLETED:
                delivery_health = "On-Time" if (not t.due_date or not t.completed_at or t.completed_at <= t.due_date) else "Completed Late"
            elif t.due_date and t.due_date < now_utc and t.status != TaskStatus.CANCELLED:
                delivery_health = "Overdue"
            else:
                delivery_health = t.status.value

            st_total = len(t.subtasks) if t.subtasks else 0
            st_done = sum(1 for s in t.subtasks if s.is_completed) if t.subtasks else 0
            st_rate = f"{round((st_done / st_total * 100), 1)}%" if st_total > 0 else ("100%" if t.status == TaskStatus.COMPLETED else "0%")

            row = [
                t.title,
                u_name,
                u_role.replace("_", " "),
                u_branch,
                u_dept,
                creator_name,
                t.priority.value,
                t.status.value,
                due_str,
                comp_str,
                delivery_health,
                st_total,
                st_done,
                st_rate,
                "Yes" if t.requires_approval else "No",
                "Yes" if t.is_recurring else "No",
            ]
            ws_tasks.append(row)
            curr_r = ws_tasks.max_row
            for c_idx in range(1, len(row) + 1):
                cell = ws_tasks.cell(row=curr_r, column=c_idx)
                cell.border = thin_border
                cell.alignment = center_align if c_idx >= 7 else left_align

        for col in ws_tasks.columns:
            max_len = max(len(str(cell.value or "")) for cell in col)
            col_letter = col[0].column_letter
            ws_tasks.column_dimensions[col_letter].width = max(max_len + 3, 12)

        out_io = io.BytesIO()
        wb.save(out_io)
        out_io.seek(0)
        return out_io.getvalue()

    @staticmethod
    async def update_task(
        session: AsyncSession,
        operator: User,
        task_id: uuid.UUID,
        task_in: TaskUpdate,
    ) -> Task:
        task = await TaskService.get_by_id(session, task_id)
        if not task:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Task not found",
            )

        validate_can_edit_or_delete_task(operator, task, action="edit")

        old_assignee_id = task.assigned_to_id
        changes = []

        if task_in.title is not None and task_in.title != task.title:
            changes.append(f"Title changed from '{task.title}' to '{task_in.title}'")
            task.title = task_in.title

        if task_in.description is not None:
            task.description = task_in.description

        if task_in.priority is not None and task_in.priority != task.priority:
            changes.append(f"Priority changed from '{task.priority.value}' to '{task_in.priority.value}'")
            task.priority = task_in.priority

        if task_in.due_date is not None:
            task.due_date = task_in.due_date

        # Re-assignment
        if task_in.assigned_to_id is not None and task_in.assigned_to_id != task.assigned_to_id:
            new_assignee = await UserService.get_by_id(session, task_in.assigned_to_id)
            if not new_assignee:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="New assignee not found",
                )
            validate_can_assign_task(operator, new_assignee)
            changes.append(f"Reassigned to {new_assignee.full_name} ({new_assignee.role.value})")
            task.assigned_to_id = new_assignee.id

        # Approval updates
        if task_in.requires_approval is not None:
            task.requires_approval = task_in.requires_approval
            changes.append(f"Requires approval set to {task_in.requires_approval}")

        if task_in.approver_id is not None:
            approver = await UserService.get_by_id(session, task_in.approver_id)
            if not approver:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Approver not found",
                )
            assignee = await UserService.get_by_id(session, task.assigned_to_id)
            if not is_eligible_approver(assignee.role, approver.role):
                raise HierarchyPermissionError(
                    f"Approver '{approver.full_name}' must be higher in hierarchy than assignee '{assignee.full_name}'."
                )
            validate_approver_scope(assignee, approver)
            task.approver_id = task_in.approver_id
            changes.append(f"Approver set to {approver.full_name}")

        # Recurrence updates
        root_parent_id = task.parent_task_id if task.parent_task_id else task.id
        root_parent = await session.get(Task, root_parent_id) if task.parent_task_id else task

        if task_in.is_recurring is not None or task_in.recurrence_pattern is not None:
            # Only task creator (or Super Admin) can modify recurrence settings
            if task.created_by_id != operator.id and operator.role != Role.SUPER_ADMIN:
                raise HierarchyPermissionError("Only the creator of the task can modify recurrence settings.")

        if task_in.is_recurring is not None:
            if task_in.is_recurring != task.is_recurring:
                changes.append(f"Recurrence {'enabled' if task_in.is_recurring else 'disabled'}")
            task.is_recurring = task_in.is_recurring
            if root_parent:
                root_parent.is_recurring = task_in.is_recurring

            if not task_in.is_recurring:
                task.next_run_date = None
                if root_parent:
                    root_parent.next_run_date = None
                # Clean up future unstarted pending child instances for this recurring series
                local_now = datetime.now().astimezone()
                end_of_today = datetime(local_now.year, local_now.month, local_now.day, 23, 59, 59, 999999, tzinfo=local_now.tzinfo)
                future_instances_stmt = select(Task).where(
                    Task.parent_task_id == root_parent_id,
                    Task.due_date > end_of_today,
                    Task.status == TaskStatus.PENDING,
                )
                future_instances = (await session.execute(future_instances_stmt)).scalars().all()
                for fi in future_instances:
                    await session.delete(fi)

        if task_in.recurrence_pattern is not None:
            task.recurrence_pattern = task_in.recurrence_pattern
            if root_parent:
                root_parent.recurrence_pattern = task_in.recurrence_pattern
        if task_in.recurrence_interval is not None:
            task.recurrence_interval = task_in.recurrence_interval
            if root_parent:
                root_parent.recurrence_interval = task_in.recurrence_interval
        if task_in.recurrence_day_of_week is not None:
            task.recurrence_day_of_week = task_in.recurrence_day_of_week
            if root_parent:
                root_parent.recurrence_day_of_week = task_in.recurrence_day_of_week
        if task_in.recurrence_days_of_week is not None:
            days_str = (
                ",".join(str(d) for d in task_in.recurrence_days_of_week)
                if task_in.recurrence_days_of_week
                else None
            )
            task.recurrence_days_of_week = days_str
            if root_parent:
                root_parent.recurrence_days_of_week = days_str
            if task_in.recurrence_days_of_week:
                task.recurrence_day_of_week = task_in.recurrence_days_of_week[0]
                if root_parent:
                    root_parent.recurrence_day_of_week = task_in.recurrence_days_of_week[0]

            # If active days of week were modified, delete any unstarted pending future instances
            # that fall on newly avoided days
            if task_in.recurrence_days_of_week:
                allowed_set = set(task_in.recurrence_days_of_week)
                local_now = datetime.now().astimezone()
                future_instances_stmt = select(Task).where(
                    Task.parent_task_id == root_parent_id,
                    Task.due_date > local_now,
                    Task.status == TaskStatus.PENDING,
                )
                future_instances = (await session.execute(future_instances_stmt)).scalars().all()
                for fi in future_instances:
                    if fi.due_date and fi.due_date.astimezone().weekday() not in allowed_set:
                        await session.delete(fi)

        if task_in.recurrence_day_of_month is not None:
            task.recurrence_day_of_month = task_in.recurrence_day_of_month
            if root_parent:
                root_parent.recurrence_day_of_month = task_in.recurrence_day_of_month
        if task_in.recurrence_end_date is not None:
            task.recurrence_end_date = task_in.recurrence_end_date
            if root_parent:
                root_parent.recurrence_end_date = task_in.recurrence_end_date

        if task.is_recurring and task.recurrence_pattern != RecurrencePattern.NONE:
            base_date = (root_parent.due_date if root_parent else None) or task.due_date or datetime.now(timezone.utc)
            next_run = calculate_next_run_date(
                pattern=task.recurrence_pattern,
                interval=task.recurrence_interval,
                base_date=base_date,
                day_of_week=task.recurrence_day_of_week,
                day_of_month=task.recurrence_day_of_month,
                days_of_week=task.recurrence_days_of_week,
            )
            task.next_run_date = next_run
            if root_parent:
                root_parent.next_run_date = next_run

        if changes:
            activity = TaskActivity(
                task_id=task.id,
                user_id=operator.id,
                action=ActivityAction.UPDATED,
                details="; ".join(changes),
            )
            session.add(activity)

        await session.commit()

        if task.is_recurring:
            try:
                await TaskService.spawn_due_recurring_tasks(session)
            except Exception:
                pass

        updated_task = await TaskService.get_by_id(session, task.id)
        await broadcaster.broadcast("TASK_UPDATED", {
            "task_id": str(task.id),
            "created_by_id": str(task.created_by_id) if task.created_by_id else None,
            "assigned_to_id": str(task.assigned_to_id) if task.assigned_to_id else None,
            "status": str(task.status.value if hasattr(task.status, "value") else task.status),
        })

        # Send notification to new assignee on reassignment
        if old_assignee_id != task.assigned_to_id and task.assigned_to_id and task.assigned_to_id != operator.id:
            try:
                from app.services.notification_service import NotificationService
                await NotificationService.create(
                    session=session,
                    user_id=task.assigned_to_id,
                    title="Task Assigned to You",
                    message=f"{operator.full_name} assigned you the task: '{task.title}'",
                    notification_type="TASK_ASSIGNED",
                    link="/tasks",
                )
            except Exception as ex:
                logger.warning(f"Failed to send task reassignment notification: {ex}")

        return updated_task

    @staticmethod
    async def delete_task(
        session: AsyncSession,
        operator: User,
        task_id: uuid.UUID,
    ) -> None:
        task = await TaskService.get_by_id(session, task_id)
        if not task:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Task not found",
            )

        validate_can_edit_or_delete_task(operator, task, action="delete")

        await session.delete(task)
        await session.commit()
        await broadcaster.broadcast("TASK_DELETED", {
            "task_id": str(task_id),
            "created_by_id": str(task.created_by_id) if task.created_by_id else None,
            "assigned_to_id": str(task.assigned_to_id) if task.assigned_to_id else None,
        })

    @staticmethod
    async def bulk_delete_tasks(
        session: AsyncSession,
        operator: User,
        task_ids: List[uuid.UUID],
    ) -> int:
        if not task_ids:
            return 0

        stmt = select(Task).where(Task.id.in_(task_ids))
        res = await session.execute(stmt)
        tasks = res.scalars().all()

        deleted_count = 0
        for task in tasks:
            try:
                validate_can_edit_or_delete_task(operator, task, action="delete")
                await session.delete(task)
                deleted_count += 1
                await broadcaster.broadcast("TASK_DELETED", {
                    "task_id": str(task.id),
                    "created_by_id": str(task.created_by_id) if task.created_by_id else None,
                    "assigned_to_id": str(task.assigned_to_id) if task.assigned_to_id else None,
                })
            except Exception:
                continue

        if deleted_count > 0:
            await session.commit()

        return deleted_count

    @staticmethod
    async def reorder_tasks(
        session: AsyncSession,
        operator: User,
        task_ids: List[uuid.UUID],
    ) -> None:
        """Update display order_index for a list of task IDs"""
        if not task_ids:
            return
        for index, task_id in enumerate(task_ids):
            stmt = select(Task).where(Task.id == task_id)
            res = await session.execute(stmt)
            task = res.scalar_one_or_none()
            if task:
                task.order_index = index
        await session.commit()

    @staticmethod
    async def get_subordinate_users(
        session: AsyncSession,
        user: User,
    ) -> List[User]:
        """
        Returns all active users who are direct or indirect subordinates of `user`
        according to the organizational hierarchy:
        Level 1: SUPER_ADMIN
        Level 2: ADMIN
        Level 3: IN_CHARGE
        Level 4: TEAM_LEADER
        Level 5: STAFF (no subordinates)
        """
        if user.role == Role.STAFF:
            return []

        stmt = select(User).where(User.is_active == True)
        res = await session.execute(stmt)
        all_users = list(res.scalars().all())
        user_map = {u.id: u for u in all_users}

        if user.role == Role.SUPER_ADMIN:
            # Super Admin is at the top of the hierarchy; all active non-superadmins are subordinates
            return [u for u in all_users if u.id != user.id and u.role != Role.SUPER_ADMIN]

        # Build map of manager_id -> direct reports
        reports_map: Dict[uuid.UUID, List[User]] = {}
        for u in all_users:
            if u.reports_to_id:
                reports_map.setdefault(u.reports_to_id, []).append(u)

        subordinate_ids: Set[uuid.UUID] = set()

        u_dept = (user.department or "").strip().lower()
        u_branch = (user.branch or "").strip().lower()

        # 1. Direct reports whose hierarchy level is below user
        for report in reports_map.get(user.id, []):
            if report.role.level > user.role.level:
                subordinate_ids.add(report.id)

        # 2. Scope-based subordinates (by role, department, and branch)
        for u in all_users:
            if u.id == user.id or u.role.level <= user.role.level:
                continue

            sub_dept = (u.department or "").strip().lower()
            sub_branch = (u.branch or "").strip().lower()

            if user.role == Role.TEAM_LEADER:
                # Team Leader oversees Staff under same department (and branch if configured)
                if u.role == Role.STAFF:
                    dept_match = (sub_dept == u_dept) if u_dept and sub_dept else (not u_dept)
                    branch_match = (sub_branch == u_branch) if u_branch and sub_branch else True
                    if dept_match and branch_match:
                        subordinate_ids.add(u.id)

            elif user.role == Role.IN_CHARGE:
                # In-Charge oversees Team Leaders and Staff under same department (and branch if configured)
                if u.role in [Role.TEAM_LEADER, Role.STAFF]:
                    dept_match = (sub_dept == u_dept) if u_dept and sub_dept else (not u_dept)
                    branch_match = (sub_branch == u_branch) if u_branch and sub_branch else True
                    if dept_match and branch_match:
                        subordinate_ids.add(u.id)

            elif user.role == Role.ADMIN:
                # Admin oversees In-Charge, Team Leaders, and Staff (within branch if configured)
                if u.role in [Role.IN_CHARGE, Role.TEAM_LEADER, Role.STAFF]:
                    branch_match = (sub_branch == u_branch) if u_branch else True
                    if branch_match:
                        subordinate_ids.add(u.id)

        # 3. Recursively add any lower-level users reporting down the lineage
        queue = list(subordinate_ids)
        while queue:
            curr_id = queue.pop(0)
            for child in reports_map.get(curr_id, []):
                if child.id not in subordinate_ids and child.role.level > user.role.level:
                    subordinate_ids.add(child.id)
                    queue.append(child.id)

        return [user_map[uid] for uid in subordinate_ids if uid in user_map]

    @staticmethod
    async def get_subordinate_today_task_status(
        session: AsyncSession,
        user: User,
    ) -> Dict[str, Any]:
        """
        Returns whether `user` is eligible to complete or submit their task for approval
        based on the status of their subordinates' today's tasks.
        Hierarchy Rule:
        "if a staff didnt complete or not submitted for approval todays recurring task or task with todays due date
         the team leader couldnt compete their task or submit thier task for approval completely and so on for all the top level"
        """
        if user.role == Role.STAFF:
            return {
                "can_complete_or_submit": True,
                "subordinates_count": 0,
                "pending_tasks_count": 0,
                "pending_tasks": [],
            }

        try:
            await TaskService.spawn_due_recurring_tasks(session)
        except Exception:
            pass

        subordinates = await TaskService.get_subordinate_users(session, user)
        if not subordinates:
            return {
                "can_complete_or_submit": True,
                "subordinates_count": 0,
                "pending_tasks_count": 0,
                "pending_tasks": [],
            }

        local_now = datetime.now().astimezone()
        today_local = local_now.strftime("%Y-%m-%d")
        today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        today_dates = {today_local, today_utc}

        # Exclude subordinates who are marked on leave for today
        # Hierarchy rule: "if a staff is marked as leave that didnt make a restriction for their team leaders
        # complete or submit for approval and so on for all the top level"
        active_subordinates = [
            s for s in subordinates
            if not (s.is_on_leave and (not s.leave_date or s.leave_date in today_dates or s.leave_date >= min(today_dates)))
        ]

        if not active_subordinates:
            return {
                "can_complete_or_submit": True,
                "subordinates_count": len(subordinates),
                "pending_tasks_count": 0,
                "pending_tasks": [],
            }

        subordinate_ids = [s.id for s in active_subordinates]

        local_now = datetime.now().astimezone()
        start_of_today = datetime(local_now.year, local_now.month, local_now.day, 0, 0, 0, tzinfo=local_now.tzinfo)
        end_of_today = datetime(local_now.year, local_now.month, local_now.day, 23, 59, 59, 999999, tzinfo=local_now.tzinfo)

        parent_ids_with_children = select(Task.parent_task_id).where(Task.parent_task_id != None)

        pending_tasks_stmt = (
            select(Task)
            .options(selectinload(Task.assigned_to))
            .where(
                Task.assigned_to_id.in_(subordinate_ids),
                Task.status.in_([TaskStatus.PENDING, TaskStatus.IN_PROGRESS]),
                ~and_(Task.is_recurring == True, Task.parent_task_id == None, Task.id.in_(parent_ids_with_children)),
                or_(
                    and_(Task.due_date >= start_of_today, Task.due_date <= end_of_today),
                    and_(Task.due_date == None, Task.created_at >= start_of_today, Task.created_at <= end_of_today),
                    and_(
                        Task.is_recurring == True,
                        or_(
                            and_(Task.due_date >= start_of_today, Task.due_date <= end_of_today),
                            and_(Task.parent_task_id == None, Task.created_at >= start_of_today, Task.created_at <= end_of_today),
                        ),
                    ),
                ),
            )
            .order_by(Task.due_date.asc().nulls_last(), Task.created_at.asc())
        )

        res = await session.execute(pending_tasks_stmt)
        uncompleted = list(res.scalars().all())

        pending_list = []
        for t in uncompleted:
            pending_list.append({
                "id": str(t.id),
                "title": t.title,
                "status": t.status.value,
                "assigned_to_id": str(t.assigned_to_id),
                "assigned_to_name": t.assigned_to.full_name if t.assigned_to else "Subordinate",
                "assigned_to_role": t.assigned_to.role.value if (t.assigned_to and hasattr(t.assigned_to.role, "value")) else "",
                "due_date": t.due_date.isoformat() if t.due_date else None,
            })

        return {
            "can_complete_or_submit": len(uncompleted) == 0,
            "subordinates_count": len(subordinates),
            "pending_tasks_count": len(uncompleted),
            "pending_tasks": pending_list,
        }

    @staticmethod
    async def validate_subordinates_today_tasks_completed(
        session: AsyncSession,
        user: User,
        task: Task,
    ) -> None:
        """
        Validates hierarchy restriction:
        "if a staff didnt complete or not submitted for approval todays recurring task or task with todays due date
         the team leader couldnt compete their task or submit thier task for approval completely and so on for all the top level"
        """
        status_data = await TaskService.get_subordinate_today_task_status(session, user)
        if status_data["can_complete_or_submit"]:
            return

        pending_tasks = status_data["pending_tasks"]
        details = []
        for t in pending_tasks[:5]:
            sub_name = t.get("assigned_to_name", "Subordinate")
            sub_role = t.get("assigned_to_role", "")
            role_str = f" ({sub_role})" if sub_role else ""
            details.append(f"• {sub_name}{role_str}: '{t.get('title')}' [Status: {t.get('status')}]")

        more = len(pending_tasks) - len(details)
        more_str = f"\n  ...and {more} more pending task(s)" if more > 0 else ""

        raise HierarchyPermissionError(
            "Hierarchy Restriction: You cannot complete or submit this task for approval until all subordinates "
            "have completed or submitted for approval today's recurring tasks and tasks due today.\n"
            "Pending subordinate tasks:\n" + "\n".join(details) + more_str
        )

    @staticmethod
    async def update_task_status(
        session: AsyncSession,
        operator: User,
        task_id: uuid.UUID,
        status_update: TaskStatusUpdate,
    ) -> Task:
        task = await TaskService.get_by_id(session, task_id)
        if not task:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Task not found",
            )

        # Validate permission for status transition
        validate_status_transition(operator, task, status_update.status)

        # Hierarchy Restriction: Subordinates must complete/submit today's recurring tasks or tasks due today
        if status_update.status in [TaskStatus.COMPLETED, TaskStatus.PENDING_APPROVAL]:
            target_user = task.assigned_to
            if not target_user:
                target_user = await UserService.get_by_id(session, task.assigned_to_id)
            await TaskService.validate_subordinates_today_tasks_completed(
                session, target_user or operator, task
            )

        old_status = task.status
        new_status = status_update.status

        task.status = new_status
        if new_status == TaskStatus.COMPLETED:
            task.completed_at = datetime.now(timezone.utc)
            # Spawn next recurring instance if applicable
            await TaskService._handle_recurring_spawn(session, task)

        # Record activity
        activity = TaskActivity(
            task_id=task.id,
            user_id=operator.id,
            action=ActivityAction.STATUS_CHANGED,
            old_value=old_status.value,
            new_value=new_status.value,
            details=status_update.comment or f"Status changed to {new_status.value}",
        )
        session.add(activity)

        if status_update.comment:
            comment = TaskComment(
                task_id=task.id,
                user_id=operator.id,
                content=f"Status update note: {status_update.comment}",
            )
            session.add(comment)

        await session.commit()

        if task.is_recurring:
            try:
                await TaskService.spawn_due_recurring_tasks(session)
            except Exception:
                pass

        updated_task = await TaskService.get_by_id(session, task.id)
        await broadcaster.broadcast("TASK_STATUS_UPDATED", {
            "task_id": str(task.id),
            "status": str(new_status.value if hasattr(new_status, "value") else new_status),
            "old_status": str(old_status.value if hasattr(old_status, "value") else old_status),
            "created_by_id": str(task.created_by_id) if task.created_by_id else None,
            "assigned_to_id": str(task.assigned_to_id) if task.assigned_to_id else None,
        })
        return updated_task

    @staticmethod
    async def submit_for_approval(
        session: AsyncSession,
        operator: User,
        task_id: uuid.UUID,
        submission: SubmitForApproval,
    ) -> Task:
        task = await TaskService.get_by_id(session, task_id)
        if not task:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Task not found",
            )

        if not task.requires_approval:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This task does not require higher-level approval.",
            )

        if task.status == TaskStatus.COMPLETED:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Task is already completed.",
            )

        # Assignee or creator or Super Admin can submit for approval
        if operator.id not in [task.assigned_to_id, task.created_by_id] and operator.role != Role.SUPER_ADMIN:
            raise HierarchyPermissionError("Only the assignee, creator, or Super Admin can submit this task for approval.")

        # Hierarchy Restriction: Subordinates must complete/submit today's recurring tasks or tasks due today
        target_user = task.assigned_to
        if not target_user:
            target_user = await UserService.get_by_id(session, task.assigned_to_id)
        await TaskService.validate_subordinates_today_tasks_completed(
            session, target_user or operator, task
        )

        old_status = task.status
        task.status = TaskStatus.PENDING_APPROVAL

        activity = TaskActivity(
            task_id=task.id,
            user_id=operator.id,
            action=ActivityAction.APPROVAL_REQUESTED,
            old_value=old_status.value,
            new_value=TaskStatus.PENDING_APPROVAL.value,
            details=submission.comments or "Submitted task for approval.",
        )
        session.add(activity)

        if submission.comments:
            comment = TaskComment(
                task_id=task.id,
                user_id=operator.id,
                content=f"[Submitted for Approval]: {submission.comments}",
            )
            session.add(comment)

        await session.commit()

        if task.is_recurring:
            try:
                await TaskService.spawn_due_recurring_tasks(session)
            except Exception:
                pass

        updated_task = await TaskService.get_by_id(session, task.id)
        await broadcaster.broadcast("TASK_STATUS_UPDATED", {
            "task_id": str(task.id),
            "status": TaskStatus.PENDING_APPROVAL.value,
            "old_status": str(old_status.value if hasattr(old_status, "value") else old_status),
            "created_by_id": str(task.created_by_id) if task.created_by_id else None,
            "assigned_to_id": str(task.assigned_to_id) if task.assigned_to_id else None,
            "approver_id": str(task.approver_id) if task.approver_id else None,
        })
        await broadcaster.broadcast("APPROVAL_STATUS_UPDATED", {
            "task_id": str(task.id),
            "type": "TASK",
            "status": "PENDING_APPROVAL",
        })

        # Send notification to designated approver
        if task.approver_id and task.approver_id != operator.id:
            try:
                from app.services.notification_service import NotificationService
                await NotificationService.create(
                    session=session,
                    user_id=task.approver_id,
                    title="Task Approval Requested",
                    message=f"{operator.full_name} submitted task '{task.title}' for your approval.",
                    notification_type="APPROVAL_REQUESTED",
                    link="/approvals",
                )
            except Exception as ex:
                logger.warning(f"Failed to send approval requested notification: {ex}")

        return updated_task

    @staticmethod
    async def process_approval_decision(
        session: AsyncSession,
        operator: User,
        task_id: uuid.UUID,
        decision: ApprovalDecision,
    ) -> Task:
        task = await TaskService.get_by_id(session, task_id)
        if not task:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Task not found",
            )

        if not task.requires_approval:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This task does not require approval.",
            )

        if task.status != TaskStatus.PENDING_APPROVAL:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Task is in '{task.status.value}' status, not 'PENDING_APPROVAL'.",
            )

        # Check authorization: designated approver, branch Admin, or Super Admin
        is_approver = (task.approver_id == operator.id)
        is_super_admin = (operator.role == Role.SUPER_ADMIN)
        is_branch_admin = False
        if operator.role == Role.ADMIN:
            if not operator.branch or not operator.branch.strip():
                is_branch_admin = True
            elif task.assigned_to and task.assigned_to.branch:
                is_branch_admin = (operator.branch.strip().lower() == task.assigned_to.branch.strip().lower())
            elif task.created_by and task.created_by.branch:
                is_branch_admin = (operator.branch.strip().lower() == task.created_by.branch.strip().lower())
            else:
                is_branch_admin = True

        if not (is_approver or is_super_admin or is_branch_admin):
            raise HierarchyPermissionError(
                "Only the designated approver, a branch Admin, or a Super Admin can approve/reject this task."
            )

        old_status = task.status

        if decision.action == ApprovalAction.APPROVE:
            # Hierarchy Restriction: Subordinates must complete/submit today's recurring tasks or tasks due today.
            # Super Admin has master provision to approve any approval assigned to anyone, overriding subordinate restrictions.
            if not is_super_admin:
                target_user = task.assigned_to
                if not target_user:
                    target_user = await UserService.get_by_id(session, task.assigned_to_id)
                await TaskService.validate_subordinates_today_tasks_completed(
                    session, target_user or operator, task
                )

            task.status = TaskStatus.COMPLETED
            task.completed_at = datetime.now(timezone.utc)
            action_type = ActivityAction.APPROVED
            if is_super_admin and task.approver_id and task.approver_id != operator.id:
                approver_name = task.approver.full_name if task.approver else "Assigned Approver"
                details = f"[Super Admin Override - Designated Approver: {approver_name}] {decision.comments or 'Task approved and closed.'}".strip()
            else:
                details = decision.comments or "Task approved and closed."

            # Spawn next recurring instance if applicable
            await TaskService._handle_recurring_spawn(session, task)
        else:
            # Reject back to IN_PROGRESS
            task.status = TaskStatus.IN_PROGRESS
            action_type = ActivityAction.REJECTED
            details = decision.comments or "Task rejected; returned to In Progress."

        activity = TaskActivity(
            task_id=task.id,
            user_id=operator.id,
            action=action_type,
            old_value=old_status.value,
            new_value=task.status.value,
            details=details,
        )
        session.add(activity)

        if decision.comments:
            prefix = "[Approved]" if decision.action == ApprovalAction.APPROVE else "[Rejected]"
            comment = TaskComment(
                task_id=task.id,
                user_id=operator.id,
                content=f"{prefix}: {decision.comments}",
            )
            session.add(comment)

        await session.commit()

        if task.is_recurring:
            try:
                await TaskService.spawn_due_recurring_tasks(session)
            except Exception:
                pass

        updated_task = await TaskService.get_by_id(session, task.id)
        await broadcaster.broadcast("TASK_STATUS_UPDATED", {
            "task_id": str(task.id),
            "status": str(task.status.value if hasattr(task.status, "value") else task.status),
            "old_status": str(old_status.value if hasattr(old_status, "value") else old_status),
            "created_by_id": str(task.created_by_id) if task.created_by_id else None,
            "assigned_to_id": str(task.assigned_to_id) if task.assigned_to_id else None,
        })
        await broadcaster.broadcast("APPROVAL_STATUS_UPDATED", {
            "task_id": str(task.id),
            "type": "TASK",
            "decision": decision.action.value if hasattr(decision.action, "value") else str(decision.action),
            "status": str(task.status.value if hasattr(task.status, "value") else task.status),
        })

        # Send notification to task assignee, creator, and designated approver if overridden
        notify_users = set()
        if task.assigned_to_id and task.assigned_to_id != operator.id:
            notify_users.add(task.assigned_to_id)
        if task.created_by_id and task.created_by_id != operator.id:
            notify_users.add(task.created_by_id)
        if is_super_admin and task.approver_id and task.approver_id != operator.id:
            notify_users.add(task.approver_id)

        for u_id in notify_users:
            try:
                from app.services.notification_service import NotificationService
                if decision.action == ApprovalAction.APPROVE:
                    n_title = "Task Approved"
                    if is_super_admin and task.approver_id and u_id == task.approver_id:
                        n_msg = f"Task '{task.title}' (assigned to you for approval) was approved by Super Admin {operator.full_name}."
                    else:
                        n_msg = f"Your task '{task.title}' was approved by {operator.full_name}."
                else:
                    n_title = "Task Approval Rejected"
                    reason = f" Reason: {decision.comments}" if decision.comments else ""
                    n_msg = f"Your task '{task.title}' was returned to In Progress by {operator.full_name}.{reason}"
                await NotificationService.create(
                    session=session,
                    user_id=u_id,
                    title=n_title,
                    message=n_msg,
                    notification_type="APPROVAL_DECIDED",
                    link="/tasks",
                )
            except Exception as ex:
                logger.warning(f"Failed to send approval decision notification: {ex}")

        return updated_task

    @staticmethod
    async def get_approval_pending_context(
        session: AsyncSession,
        task_id: uuid.UUID,
    ) -> Dict[str, Any]:
        """
        Retrieves pending tasks context for Super Admin approval confirmation:
        - The user to whom approval/task is assigned (designated approver and/or task assignee)
        - Tasks pending for that user
        - Tasks pending for all users who come under them in the hierarchy
        """
        task = await TaskService.get_by_id(session, task_id)
        if not task:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Task not found",
            )

        local_now = datetime.now().astimezone()
        today_d = local_now.date()

        async def build_user_summary(u: Optional[User]) -> Optional[Dict[str, Any]]:
            if not u:
                return None

            # 1. Tasks directly assigned to this user that are pending/in progress
            pending_stmt = (
                select(Task)
                .where(
                    Task.assigned_to_id == u.id,
                    Task.id != task.id,
                    Task.status.in_([TaskStatus.PENDING, TaskStatus.IN_PROGRESS, TaskStatus.PENDING_APPROVAL]),
                )
                .order_by(Task.due_date.asc().nulls_last(), Task.created_at.desc())
            )
            res = await session.execute(pending_stmt)
            user_tasks = list(res.scalars().all())

            user_pending_items = []
            for t in user_tasks:
                due_d = t.due_date.date() if t.due_date else None
                user_pending_items.append({
                    "id": str(t.id),
                    "title": t.title,
                    "status": t.status.value if hasattr(t.status, "value") else str(t.status),
                    "priority": t.priority.value if hasattr(t.priority, "value") else str(t.priority),
                    "due_date": t.due_date.isoformat() if t.due_date else None,
                    "is_overdue": (due_d < today_d) if due_d else False,
                    "is_due_today": (due_d == today_d) if due_d else False,
                    "assigned_to_id": str(u.id),
                    "assigned_to_name": u.full_name,
                    "assigned_to_role": u.role.value if hasattr(u.role, "value") else str(u.role),
                })

            # 2. Subordinates who come under this user in the hierarchy
            subordinates = await TaskService.get_subordinate_users(session, u)
            subordinate_pending_items = []
            if subordinates:
                sub_ids = [s.id for s in subordinates]
                sub_stmt = (
                    select(Task)
                    .options(selectinload(Task.assigned_to))
                    .where(
                        Task.assigned_to_id.in_(sub_ids),
                        Task.id != task.id,
                        Task.status.in_([TaskStatus.PENDING, TaskStatus.IN_PROGRESS, TaskStatus.PENDING_APPROVAL]),
                    )
                    .order_by(Task.due_date.asc().nulls_last(), Task.created_at.desc())
                )
                sub_res = await session.execute(sub_stmt)
                sub_tasks = list(sub_res.scalars().all())

                for t in sub_tasks:
                    due_d = t.due_date.date() if t.due_date else None
                    subordinate_pending_items.append({
                        "id": str(t.id),
                        "title": t.title,
                        "status": t.status.value if hasattr(t.status, "value") else str(t.status),
                        "priority": t.priority.value if hasattr(t.priority, "value") else str(t.priority),
                        "due_date": t.due_date.isoformat() if t.due_date else None,
                        "is_overdue": (due_d < today_d) if due_d else False,
                        "is_due_today": (due_d == today_d) if due_d else False,
                        "assigned_to_id": str(t.assigned_to_id) if t.assigned_to_id else None,
                        "assigned_to_name": t.assigned_to.full_name if t.assigned_to else "Subordinate",
                        "assigned_to_role": t.assigned_to.role.value if (t.assigned_to and hasattr(t.assigned_to.role, "value")) else "",
                    })

            return {
                "user_id": str(u.id),
                "full_name": u.full_name,
                "email": u.email,
                "role": u.role.value if hasattr(u.role, "value") else str(u.role),
                "branch": u.branch,
                "department": u.department,
                "user_pending_tasks": user_pending_items,
                "subordinates_count": len(subordinates),
                "subordinates_pending_tasks": subordinate_pending_items,
            }

        approver_summary = await build_user_summary(task.approver)
        assignee_summary = await build_user_summary(task.assigned_to)

        primary_summary = approver_summary or assignee_summary
        if not primary_summary:
            primary_summary = {
                "user_id": "",
                "full_name": "Unassigned",
                "email": "",
                "role": "",
                "branch": None,
                "department": None,
                "user_pending_tasks": [],
                "subordinates_count": 0,
                "subordinates_pending_tasks": [],
            }

        total_pending = len(primary_summary["user_pending_tasks"]) + len(primary_summary["subordinates_pending_tasks"])

        return {
            "task_id": str(task.id),
            "task_title": task.title,
            "approver": approver_summary,
            "assignee": assignee_summary,
            "primary_user": primary_summary,
            "total_pending_count": total_pending,
        }

    @staticmethod
    async def _copy_subtasks_to_recurring_instance(
        session: AsyncSession,
        root_parent: Task,
        target_instance: Task,
    ) -> int:
        """
        Copies all subtasks defined on the recurring task template (or latest instance)
        to the newly spawned recurring task instance, resetting is_completed=False and
        updating the due_date to match the target instance.
        """
        # 1. Fetch subtasks from the root parent template
        subtasks_stmt = (
            select(Subtask)
            .where(Subtask.task_id == root_parent.id)
            .order_by(Subtask.created_at.asc())
        )
        template_subtasks = list((await session.execute(subtasks_stmt)).scalars().all())

        # 2. Check if any previous child instance has additional subtasks not yet in root_parent
        if root_parent.child_instances:
            existing_titles = {s.title.strip().lower() for s in template_subtasks}
            for child in reversed(root_parent.child_instances):
                if child.id == target_instance.id:
                    continue
                child_stmt = (
                    select(Subtask)
                    .where(Subtask.task_id == child.id)
                    .order_by(Subtask.created_at.asc())
                )
                child_subtasks = (await session.execute(child_stmt)).scalars().all()
                for cs in child_subtasks:
                    cs_title = cs.title.strip().lower()
                    if cs_title not in existing_titles:
                        # Also backport these subtasks to the root_parent template for future recurrences
                        backport_sub = Subtask(
                            task_id=root_parent.id,
                            title=cs.title,
                            description=cs.description,
                            due_date=root_parent.due_date,
                            assigned_to_id=cs.assigned_to_id or root_parent.assigned_to_id,
                            created_by_id=cs.created_by_id or root_parent.created_by_id,
                            is_completed=False,
                        )
                        session.add(backport_sub)
                        template_subtasks.append(backport_sub)
                        existing_titles.add(cs_title)

        copied_count = 0
        for s in template_subtasks:
            new_subtask = Subtask(
                task_id=target_instance.id,
                title=s.title,
                description=s.description,
                due_date=target_instance.due_date,
                assigned_to_id=s.assigned_to_id or target_instance.assigned_to_id,
                created_by_id=s.created_by_id or target_instance.created_by_id,
                is_completed=False,
            )
            session.add(new_subtask)
            copied_count += 1

        if copied_count > 0:
            await session.flush()
        return copied_count

    @staticmethod
    async def spawn_due_recurring_tasks(session: AsyncSession) -> List[Task]:
        """
        Ensures that for all active recurring task templates:
        1. An instance exists for TODAY.
        2. Tomorrow's (or next occurrence's) instance is pre-spawned and ready in "Upcoming".
        3. Never blocked by unfinished past tasks.
        4. Subtasks are replicated with is_completed=False.
        """
        local_now = datetime.now().astimezone()
        local_tz = local_now.tzinfo
        today_date = local_now.date()
        tomorrow_date = today_date + timedelta(days=1)

        # Query all active root recurring templates
        stmt = (
            select(Task)
            .where(
                Task.is_recurring == True,
                Task.parent_task_id == None,
            )
            .options(
                selectinload(Task.child_instances),
                selectinload(Task.subtasks),
                selectinload(Task.assigned_to),
            )
        )
        result = await session.execute(stmt)
        recurring_templates = result.scalars().all()

        # Batch-query all attendance records with ON_LEAVE status for assignees
        assigned_user_ids = list({t.assigned_to_id for t in recurring_templates if t.assigned_to_id})
        leave_records: Set[Tuple[uuid.UUID, str]] = set()
        if assigned_user_ids:
            att_stmt = select(Attendance.user_id, Attendance.date).where(
                Attendance.user_id.in_(assigned_user_ids),
                Attendance.status == AttendanceStatus.ON_LEAVE,
            )
            att_res = await session.execute(att_stmt)
            leave_records = {(r[0], r[1]) for r in att_res.all()}

        spawned: List[Task] = []
        deleted_tasks: List[Task] = []
        for template in recurring_templates:
            # Backfill root template due_date if missing
            if template.due_date is None:
                template.due_date = template.created_at or local_now

            # Reference time of day and timezone for instances
            ref_dt = template.due_date or template.created_at or local_now
            ref_local = ref_dt.astimezone(local_tz)
            ref_time = ref_local.time()

            # Gather all existing calendar dates where an instance already exists in this recurring series
            existing_dates = set()
            root_date = template.due_date.astimezone(local_tz).date()
            existing_dates.add(root_date)

            # Check existing child instances: if any pending instance falls on a leave day for assignee, delete it
            for child in list(template.child_instances):
                if child.due_date:
                    child_date = child.due_date.astimezone(local_tz).date()
                    if (
                        child.status == TaskStatus.PENDING
                        and template.assigned_to
                        and TaskService.is_user_on_leave_for_date(template.assigned_to, child_date, leave_records)
                    ):
                        logger.info(
                            f"Deleting auto-spawned pending recurring task '{child.title}' (ID: {child.id}) "
                            f"for {child_date} because assignee '{template.assigned_to.full_name}' is on leave."
                        )
                        await session.delete(child)
                        deleted_tasks.append(child)
                        existing_dates.add(child_date)
                    else:
                        existing_dates.add(child_date)

            # Determine active allowed days of week
            allowed_days = parse_days_of_week(template.recurrence_days_of_week)
            if allowed_days is None and template.recurrence_day_of_week is not None and 0 <= template.recurrence_day_of_week <= 6:
                allowed_days = [template.recurrence_day_of_week]

            # If root template itself is PENDING, has no child instances yet, and is scheduled on a leave day,
            # advance root template due_date to the first recurrence date where assignee is not on leave
            if (
                not template.child_instances
                and template.status == TaskStatus.PENDING
                and template.assigned_to
                and TaskService.is_user_on_leave_for_date(template.assigned_to, root_date, leave_records)
            ):
                cand_dt = template.due_date
                max_adv = 30
                while max_adv > 0:
                    cand_dt = calculate_next_run_date(
                        pattern=template.recurrence_pattern,
                        interval=template.recurrence_interval,
                        base_date=cand_dt,
                        day_of_week=template.recurrence_day_of_week,
                        day_of_month=template.recurrence_day_of_month,
                        days_of_week=allowed_days or template.recurrence_days_of_week,
                    )
                    if not cand_dt:
                        break
                    cand_date = cand_dt.astimezone(local_tz).date()
                    if not TaskService.is_user_on_leave_for_date(template.assigned_to, cand_date, leave_records):
                        template.due_date = cand_dt
                        root_date = cand_date
                        existing_dates = {root_date}
                        break
                    max_adv -= 1

            # Check if recurrence end date has passed
            if template.recurrence_end_date:
                end_date = template.recurrence_end_date.astimezone(local_tz).date()
                if today_date > end_date:
                    template.is_recurring = False
                    template.next_run_date = None
                    continue

            # 1. Ensure instance for TODAY exists (only if today is an active recurrence day and assignee is NOT on leave)
            today_weekday = today_date.weekday()  # 0 = Monday ... 6 = Sunday
            should_spawn_today = True
            if allowed_days is not None:
                if today_weekday not in allowed_days:
                    should_spawn_today = False
            elif template.recurrence_pattern == RecurrencePattern.WEEKLY and template.recurrence_day_of_week is not None:
                if today_weekday != template.recurrence_day_of_week:
                    should_spawn_today = False

            if should_spawn_today and today_date not in existing_dates:
                assignee_on_leave_today = (
                    template.assigned_to is not None
                    and TaskService.is_user_on_leave_for_date(template.assigned_to, today_date, leave_records)
                )
                if assignee_on_leave_today:
                    logger.info(
                        f"Skipping recurring task '{template.title}' (ID: {template.id}) for today ({today_date}) "
                        f"because assigned user '{template.assigned_to.full_name}' is marked on leave."
                    )
                    existing_dates.add(today_date)
                else:
                    today_due = datetime.combine(today_date, ref_time, tzinfo=local_tz)
                    today_task = Task(
                        title=template.title,
                        description=template.description,
                        priority=template.priority,
                        status=TaskStatus.PENDING,
                        due_date=today_due,
                        created_by_id=template.created_by_id,
                        assigned_to_id=template.assigned_to_id,
                        requires_approval=template.requires_approval,
                        approver_id=template.approver_id,
                        is_recurring=True,
                        recurrence_pattern=template.recurrence_pattern,
                        recurrence_interval=template.recurrence_interval,
                        recurrence_day_of_week=template.recurrence_day_of_week,
                        recurrence_days_of_week=template.recurrence_days_of_week,
                        recurrence_day_of_month=template.recurrence_day_of_month,
                        recurrence_end_date=template.recurrence_end_date,
                        parent_task_id=template.id,
                    )
                    session.add(today_task)
                    await session.flush()

                    # Replicate subtasks
                    await TaskService._copy_subtasks_to_recurring_instance(
                        session=session,
                        root_parent=template,
                        target_instance=today_task,
                    )

                    activity = TaskActivity(
                        task_id=today_task.id,
                        user_id=template.created_by_id,
                        action=ActivityAction.RECURRENCE_GENERATED,
                        details="Scheduled instance generated for today's run.",
                    )
                    session.add(activity)
                    spawned.append(today_task)
                    existing_dates.add(today_date)

            # 2. Ensure upcoming instance exists for the NEXT valid occurrence so it appears in "Upcoming"
            today_dt = datetime.combine(today_date, ref_time, tzinfo=local_tz)
            next_calc = calculate_next_run_date(
                pattern=template.recurrence_pattern,
                interval=template.recurrence_interval,
                base_date=today_dt,
                day_of_week=template.recurrence_day_of_week,
                day_of_month=template.recurrence_day_of_month,
                days_of_week=allowed_days or template.recurrence_days_of_week,
            )
            target_upcoming_date = next_calc.astimezone(local_tz).date() if next_calc else None

            # Skip upcoming dates where the assigned user is marked on leave
            max_lookahead = 30
            while (
                target_upcoming_date
                and template.assigned_to
                and TaskService.is_user_on_leave_for_date(template.assigned_to, target_upcoming_date, leave_records)
                and max_lookahead > 0
            ):
                logger.info(
                    f"Skipping upcoming recurrence date {target_upcoming_date} for '{template.title}' "
                    f"because assigned user '{template.assigned_to.full_name}' is on leave."
                )
                existing_dates.add(target_upcoming_date)
                cand_dt = datetime.combine(target_upcoming_date, ref_time, tzinfo=local_tz)
                next_calc = calculate_next_run_date(
                    pattern=template.recurrence_pattern,
                    interval=template.recurrence_interval,
                    base_date=cand_dt,
                    day_of_week=template.recurrence_day_of_week,
                    day_of_month=template.recurrence_day_of_month,
                    days_of_week=allowed_days or template.recurrence_days_of_week,
                )
                target_upcoming_date = next_calc.astimezone(local_tz).date() if next_calc else None
                max_lookahead -= 1

            if target_upcoming_date and target_upcoming_date not in existing_dates:
                can_spawn_upcoming = True
                if template.recurrence_end_date:
                    end_date = template.recurrence_end_date.astimezone(local_tz).date()
                    if target_upcoming_date > end_date:
                        can_spawn_upcoming = False

                if can_spawn_upcoming:
                    upcoming_due = datetime.combine(target_upcoming_date, ref_time, tzinfo=local_tz)
                    upcoming_task = Task(
                        title=template.title,
                        description=template.description,
                        priority=template.priority,
                        status=TaskStatus.PENDING,
                        due_date=upcoming_due,
                        created_by_id=template.created_by_id,
                        assigned_to_id=template.assigned_to_id,
                        requires_approval=template.requires_approval,
                        approver_id=template.approver_id,
                        is_recurring=True,
                        recurrence_pattern=template.recurrence_pattern,
                        recurrence_interval=template.recurrence_interval,
                        recurrence_day_of_week=template.recurrence_day_of_week,
                        recurrence_days_of_week=template.recurrence_days_of_week,
                        recurrence_day_of_month=template.recurrence_day_of_month,
                        recurrence_end_date=template.recurrence_end_date,
                        parent_task_id=template.id,
                    )
                    session.add(upcoming_task)
                    await session.flush()

                    await TaskService._copy_subtasks_to_recurring_instance(
                        session=session,
                        root_parent=template,
                        target_instance=upcoming_task,
                    )

                    activity = TaskActivity(
                        task_id=upcoming_task.id,
                        user_id=template.created_by_id,
                        action=ActivityAction.RECURRENCE_GENERATED,
                        details="Upcoming scheduled instance generated for upcoming queue.",
                    )
                    session.add(activity)
                    spawned.append(upcoming_task)
                    existing_dates.add(target_upcoming_date)

            # Update next_run_date to next scheduled run date after the spawned dates
            latest_date = max(existing_dates) if existing_dates else today_date
            latest_dt = datetime.combine(latest_date, ref_time, tzinfo=local_tz)
            template.next_run_date = calculate_next_run_date(
                pattern=template.recurrence_pattern,
                interval=template.recurrence_interval,
                base_date=latest_dt,
                day_of_week=template.recurrence_day_of_week,
                day_of_month=template.recurrence_day_of_month,
                days_of_week=allowed_days or template.recurrence_days_of_week,
            )

        if spawned or deleted_tasks:
            await session.commit()
            for t in spawned:
                await broadcaster.broadcast("TASK_CREATED", {
                    "task_id": str(t.id),
                    "created_by_id": str(t.created_by_id) if t.created_by_id else None,
                    "assigned_to_id": str(t.assigned_to_id) if t.assigned_to_id else None,
                    "status": str(t.status.value if hasattr(t.status, "value") else t.status),
                })
            for dt in deleted_tasks:
                await broadcaster.broadcast("TASK_DELETED", {
                    "task_id": str(dt.id),
                })

        return spawned

    @staticmethod
    async def _handle_recurring_spawn(session: AsyncSession, task: Task) -> Optional[Task]:
        """
        When a recurring task is completed (or approved), ensures the recurrence schedule is updated
        and tomorrow's upcoming instance is ready in the upcoming section.
        """
        if not task.is_recurring:
            return None
        spawned = await TaskService.spawn_due_recurring_tasks(session)
        return spawned[0] if spawned else None

    @staticmethod
    async def add_comment(
        session: AsyncSession,
        operator: User,
        task_id: uuid.UUID,
        content: str,
    ) -> TaskComment:
        task = await TaskService.get_by_id(session, task_id, current_user=operator)
        if not task:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Task not found",
            )

        comment = TaskComment(
            task_id=task.id,
            user_id=operator.id,
            content=content,
        )
        session.add(comment)
        await session.commit()
        await session.refresh(comment)
        return comment

    @staticmethod
    async def get_comments(
        session: AsyncSession,
        operator: User,
        task_id: uuid.UUID,
    ) -> List[TaskComment]:
        task = await TaskService.get_by_id(session, task_id, current_user=operator)
        if not task:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Task not found",
            )

        stmt = (
            select(TaskComment)
            .where(TaskComment.task_id == task_id)
            .options(selectinload(TaskComment.user))
            .order_by(TaskComment.created_at.asc())
        )
        result = await session.execute(stmt)
        return result.scalars().all()

    @staticmethod
    async def get_activities(
        session: AsyncSession,
        operator: User,
        task_id: uuid.UUID,
    ) -> List[TaskActivity]:
        task = await TaskService.get_by_id(session, task_id, current_user=operator)
        if not task:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Task not found",
            )

        stmt = (
            select(TaskActivity)
            .where(TaskActivity.task_id == task_id)
            .options(selectinload(TaskActivity.user))
            .order_by(TaskActivity.created_at.desc())
        )
        result = await session.execute(stmt)
        return result.scalars().all()

