import pytest
import uuid
from datetime import datetime, timedelta, timezone
from httpx import AsyncClient
from sqlalchemy import select

from app.db.seed_demo_data import seed_data
from app.db.session import AsyncSessionLocal
from app.models.attendance import Attendance, AttendanceStatus
from app.models.salary_schedule import SalarySchedule
from app.models.user import User, Role
from app.services.salary_service import SalaryService
from app.services.user_service import UserService


@pytest.mark.asyncio
async def test_one_day_leave_expiration():
    """
    Verify requirement:
    "when a user mark on leave , only one day is the age of that leave , after one day it need to reset to not on leave"
    """
    await seed_data()

    async with AsyncSessionLocal() as session:
        # Fetch staff1
        stmt = select(User).where(User.email == "staff1@example.com")
        staff = (await session.execute(stmt)).scalar_one()

        # Set leave date to yesterday (expired)
        local_now = datetime.now().astimezone()
        yesterday_str = (local_now - timedelta(days=1)).strftime("%Y-%m-%d")

        staff.is_on_leave = True
        staff.leave_date = yesterday_str
        staff.leave_reason = "Sick leave yesterday"
        await session.commit()

        # Call check_and_reset_expired_leaves
        reset_count = await UserService.check_and_reset_expired_leaves(session)
        assert reset_count >= 1

        # Re-fetch and verify user has been reset to NOT on leave
        await session.refresh(staff)
        assert staff.is_on_leave is False
        assert staff.leave_date is None
        assert staff.leave_reason is None


@pytest.mark.asyncio
async def test_salary_schedule_crud_and_calculations(async_client: AsyncClient):
    """
    Verify Salary Schedule CRUD and automatic rate calculations:
    monthly basic salary = 10000
    monthly working days = 26
    daily working hours = 9 hrs
    overtime hourly rate = 1.25x
    per day working salary = 10000/26 = 384.62
    per hour working salary = 384.62/9 = 42.73
    overtime working salary = 1.25 x 42.73 = 53.41
    """
    await seed_data()

    # Login as Super Admin
    sa_res = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "superadmin@example.com", "password": "SuperAdmin@123"},
    )
    assert sa_res.status_code == 200
    sa_headers = {"Authorization": f"Bearer {sa_res.json()['access_token']}"}

    # 1. Create a new salary schedule
    payload = {
        "name": "Standard Engineering 10K",
        "monthly_basic_salary": 10000.0,
        "monthly_working_days": 26.0,
        "daily_working_hours": 9.0,
        "overtime_rate_multiplier": 1.25,
        "description": "Standard 10K / 26d / 9h schedule",
    }
    create_res = await async_client.post(
        "/api/v1/salary-schedules",
        json=payload,
        headers=sa_headers,
    )
    assert create_res.status_code == 201
    created_sched = create_res.json()
    schedule_id = created_sched["id"]

    assert created_sched["name"] == "Standard Engineering 10K"
    assert created_sched["monthly_basic_salary"] == 10000.0
    assert created_sched["monthly_working_days"] == 26.0
    assert created_sched["daily_working_hours"] == 9.0
    assert created_sched["overtime_rate_multiplier"] == 1.25

    # Check calculated properties
    assert created_sched["per_day_salary"] == 384.62
    assert created_sched["per_hour_salary"] in [42.73, 42.74]
    assert created_sched["overtime_hourly_salary"] in [53.41, 53.42, 53.43]

    # 2. Get by ID
    get_res = await async_client.get(f"/api/v1/salary-schedules/{schedule_id}", headers=sa_headers)
    assert get_res.status_code == 200
    assert get_res.json()["name"] == "Standard Engineering 10K"

    # 3. Update schedule
    update_res = await async_client.put(
        f"/api/v1/salary-schedules/{schedule_id}",
        json={"name": "Standard Engineering 10K Updated", "description": "Updated notes"},
        headers=sa_headers,
    )
    assert update_res.status_code == 200
    assert update_res.json()["name"] == "Standard Engineering 10K Updated"

    # 4. Non-admin user cannot delete schedule
    staff_res = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "staff1@example.com", "password": "Staff@123"},
    )
    staff_headers = {"Authorization": f"Bearer {staff_res.json()['access_token']}"}

    del_forbidden = await async_client.delete(f"/api/v1/salary-schedules/{schedule_id}", headers=staff_headers)
    assert del_forbidden.status_code == 403

    # 5. Delete schedule by Super Admin
    del_res = await async_client.delete(f"/api/v1/salary-schedules/{schedule_id}", headers=sa_headers)
    assert del_res.status_code == 204


@pytest.mark.asyncio
async def test_salary_calculation_with_half_day_and_overtime(async_client: AsyncClient):
    """
    Verify:
    1. Employee can see their own salary statement.
    2. Admin/Super Admin can assign salary schedule to user.
    3. Half-day leave is integrated: deducted as 0.5 day or credited as 0.5 day worked.
    4. Overtime hours beyond daily working hours are credited at overtime_hourly_salary.
    """
    await seed_data()

    # Login as Super Admin
    sa_res = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "superadmin@example.com", "password": "SuperAdmin@123"},
    )
    sa_headers = {"Authorization": f"Bearer {sa_res.json()['access_token']}"}

    # Login as Staff 1
    staff_res = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "staff1@example.com", "password": "Staff@123"},
    )
    staff_headers = {"Authorization": f"Bearer {staff_res.json()['access_token']}"}
    staff1_id = staff_res.json()["user"]["id"]

    # Step 1: Create a Salary Schedule
    sched_payload = {
        "name": "General Tech Shift (10K/26d/9h)",
        "monthly_basic_salary": 10000.0,
        "monthly_working_days": 26.0,
        "daily_working_hours": 9.0,
        "overtime_rate_multiplier": 1.25,
    }
    create_res = await async_client.post("/api/v1/salary-schedules", json=sched_payload, headers=sa_headers)
    assert create_res.status_code == 201
    sched_id = create_res.json()["id"]

    # Step 2: Assign Schedule to Staff 1
    assign_res = await async_client.put(
        f"/api/v1/salary/users/{staff1_id}/schedule",
        json={"salary_schedule_id": sched_id},
        headers=sa_headers,
    )
    assert assign_res.status_code == 200
    assert assign_res.json()["salary_schedule_id"] == sched_id

    # Step 3: Insert Attendance Records for month 2026-11
    # - Day 1 (2026-11-02): 9 hours worked, PRESENT (1 day, 0 OT)
    # - Day 2 (2026-11-03): 11 hours worked, PRESENT (1 day, 2 hrs OT)
    # - Day 3 (2026-11-04): 4 hours worked, HALF_DAY (0.5 day, 0 OT)
    # - Day 4 (2026-11-05): 0 hours worked, ON_LEAVE (0 day, 0 OT)
    async with AsyncSessionLocal() as session:
        records = [
            Attendance(
                user_id=uuid.UUID(staff1_id),
                date="2026-11-02",
                check_in_time=datetime(2026, 11, 2, 9, 0, 0, tzinfo=timezone.utc),
                check_out_time=datetime(2026, 11, 2, 18, 0, 0, tzinfo=timezone.utc),
                total_hours=9.0,
                status=AttendanceStatus.PRESENT,
            ),
            Attendance(
                user_id=uuid.UUID(staff1_id),
                date="2026-11-03",
                check_in_time=datetime(2026, 11, 3, 9, 0, 0, tzinfo=timezone.utc),
                check_out_time=datetime(2026, 11, 3, 20, 0, 0, tzinfo=timezone.utc),
                total_hours=11.0,
                status=AttendanceStatus.PRESENT,
            ),
            Attendance(
                user_id=uuid.UUID(staff1_id),
                date="2026-11-04",
                check_in_time=datetime(2026, 11, 4, 9, 0, 0, tzinfo=timezone.utc),
                check_out_time=datetime(2026, 11, 4, 13, 0, 0, tzinfo=timezone.utc),
                total_hours=4.0,
                status=AttendanceStatus.HALF_DAY,
            ),
            Attendance(
                user_id=uuid.UUID(staff1_id),
                date="2026-11-05",
                check_in_time=datetime(2026, 11, 5, 9, 0, 0, tzinfo=timezone.utc),
                total_hours=0.0,
                status=AttendanceStatus.ON_LEAVE,
            ),
        ]
        session.add_all(records)
        await session.commit()

    # Step 4: Staff 1 checks their own salary statement for 2026-11
    calc_res = await async_client.get("/api/v1/salary/my-salary?month=2026-11", headers=staff_headers)
    assert calc_res.status_code == 200
    calc = calc_res.json()

    assert calc["has_salary_schedule"] is True
    assert calc["salary_schedule_name"] == "General Tech Shift (10K/26d/9h)"
    assert calc["monthly_basic_salary"] == 10000.0
    assert calc["monthly_working_days"] == 26.0
    assert calc["daily_working_hours"] == 9.0
    assert calc["overtime_rate_multiplier"] == 1.25

    # Rates
    assert calc["per_day_salary"] == 384.62
    assert calc["per_hour_salary"] in [42.73, 42.74]
    assert calc["overtime_hourly_salary"] in [53.41, 53.42, 53.43]

    # Attendance summary
    assert calc["present_days"] == 2.0
    assert calc["half_days"] == 1.0
    assert calc["leave_days"] == 1.0
    assert calc["effective_working_days"] == 2.5  # 2 full + 0.5 half
    assert calc["total_overtime_hours"] == 2.0  # 11 - 9 on Day 2

    # Financials
    # Earned basic: 2.5 days * 384.62 = 961.55
    assert calc["earned_basic_salary"] == 961.55
    # Half day deduction: 1 half day * (384.62 * 0.5) = 192.31
    assert calc["half_day_deduction"] == 192.31
    # Overtime pay: 2.0 hrs * overtime_hourly_salary
    assert abs(calc["overtime_pay"] - round(2.0 * calc["overtime_hourly_salary"], 2)) < 0.01
    # Net salary: earned_basic + overtime_pay
    assert abs(calc["net_salary"] - round(calc["earned_basic_salary"] + calc["overtime_pay"], 2)) < 0.01

    # Step 5: Mark a Paid Leave day via /users/{id}/leave and verify salary includes it
    paid_leave_res = await async_client.post(
        f"/api/v1/users/{staff1_id}/leave",
        json={
            "is_on_leave": True,
            "is_paid_leave": True,
            "leave_date": "2026-11-06",
            "leave_reason": "Approved Paid Leave",
        },
        headers=sa_headers,
    )
    assert paid_leave_res.status_code == 200, paid_leave_res.text

    calc2_res = await async_client.get("/api/v1/salary/my-salary?month=2026-11", headers=staff_headers)
    assert calc2_res.status_code == 200
    calc2 = calc2_res.json()
    assert calc2["paid_leave_days"] == 1.0
    assert calc2["leave_days"] == 1.0
    assert calc2["effective_working_days"] == 3.5  # 2 present + 1 paid leave + 0.5 half
    assert calc2["earned_basic_salary"] == round(3.5 * calc2["per_day_salary"], 2)
