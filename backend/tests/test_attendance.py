import pytest
import ipaddress
from httpx import AsyncClient
from app.db.seed_demo_data import seed_data
from app.services.attendance_service import is_ip_in_network, parse_clean_ip
from app.core.ip_utils import clean_ip_str


@pytest.mark.asyncio
async def test_attendance_checkin_checkout_and_report_flow(async_client: AsyncClient):
    await seed_data()

    # 1. Login as Staff
    staff_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "staff1@example.com", "password": "Staff@123"},
    )
    assert staff_login.status_code == 200
    staff_token = staff_login.json()["access_token"]
    staff_headers = {
        "Authorization": f"Bearer {staff_token}",
        "CF-Connecting-IP": "103.70.197.110",  # Office Public WAN IP
    }
    staff_id = staff_login.json()["user"]["id"]

    # 2. Check today's status initially (should not be checked in)
    initial_status = await async_client.get("/api/v1/attendance/today", headers=staff_headers)
    assert initial_status.status_code == 200
    assert initial_status.json()["is_checked_in"] is False
    assert initial_status.json()["is_checked_out"] is False

    # 3. Perform Check-In
    check_in_res = await async_client.post(
        "/api/v1/attendance/check-in",
        json={"note": "Office desk work at Kochi"},
        headers=staff_headers,
    )
    assert check_in_res.status_code == 201
    check_in_data = check_in_res.json()
    assert check_in_data["status"] == "CHECKED_IN"
    assert check_in_data["check_in_time"] is not None
    assert check_in_data["check_out_time"] is None
    assert "Office desk work" in check_in_data["check_in_note"]

    # 4. Attempt duplicate check-in (should fail with 400)
    dup_res = await async_client.post(
        "/api/v1/attendance/check-in",
        json={"note": "Duplicate check-in"},
        headers=staff_headers,
    )
    assert dup_res.status_code == 400

    # 5. Check today's status (should now be checked in)
    status_mid = await async_client.get("/api/v1/attendance/today", headers=staff_headers)
    assert status_mid.status_code == 200
    assert status_mid.json()["is_checked_in"] is True
    assert status_mid.json()["is_checked_out"] is False

    # 6. Perform Check-Out
    check_out_res = await async_client.post(
        "/api/v1/attendance/check-out",
        json={"note": "Completed daily tasks and sprint review"},
        headers=staff_headers,
    )
    assert check_out_res.status_code == 200
    check_out_data = check_out_res.json()
    assert check_out_data["check_out_time"] is not None
    assert check_out_data["total_hours"] >= 0.0
    assert check_out_data["status"] in ["PRESENT", "HALF_DAY"]
    assert "Completed daily tasks" in check_out_data["check_out_note"]

    # 7. Check today's status after checkout
    status_final = await async_client.get("/api/v1/attendance/today", headers=staff_headers)
    assert status_final.status_code == 200
    assert status_final.json()["is_checked_in"] is True
    assert status_final.json()["is_checked_out"] is True

    # 8. Check personal attendance history
    my_hist = await async_client.get("/api/v1/attendance/my-history", headers=staff_headers)
    assert my_hist.status_code == 200
    hist_json = my_hist.json()
    assert hist_json["total"] >= 1
    assert hist_json["items"][0]["user_id"] == staff_id

    # 9. Login as Super Admin to verify attendance report and Excel export
    sa_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "superadmin@example.com", "password": "SuperAdmin@123"},
    )
    assert sa_login.status_code == 200
    sa_headers = {"Authorization": f"Bearer {sa_login.json()['access_token']}"}

    report_res = await async_client.get("/api/v1/attendance/report", headers=sa_headers)
    assert report_res.status_code == 200
    rep_json = report_res.json()
    assert rep_json["total"] >= 1
    assert "summary" in rep_json
    assert rep_json["summary"]["total_records"] >= 1

    # 10. Test Excel Export
    export_res = await async_client.get("/api/v1/attendance/export", headers=sa_headers)
    assert export_res.status_code == 200
    assert "spreadsheetml" in export_res.headers["content-type"]
    assert len(export_res.content) > 100


@pytest.mark.asyncio
async def test_off_network_checkin_requires_approval_and_appears_in_approvals(async_client: AsyncClient):
    await seed_data()

    # Login as Staff 2
    staff_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "staff2@example.com", "password": "Staff@123"},
    )
    assert staff_login.status_code == 200
    staff_token = staff_login.json()["access_token"]
    staff_headers = {
        "Authorization": f"Bearer {staff_token}",
        "CF-Connecting-IP": "10.0.0.55",  # Off-network IP
    }

    # Perform off-network check-in
    check_in_res = await async_client.post(
        "/api/v1/attendance/check-in",
        json={
            "note": "Field site inspection",
            "latitude": 10.8505,
            "longitude": 76.2711,
            "accuracy": 15.0,
        },
        headers=staff_headers,
    )
    assert check_in_res.status_code == 201
    rec = check_in_res.json()
    assert rec["requires_approval"] is True
    assert rec["approval_status"] == "PENDING"
    assert rec["latitude"] == 10.8505
    assert rec["longitude"] == 76.2711

    # Login as Super Admin to verify the pending approval appears
    sa_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "superadmin@example.com", "password": "SuperAdmin@123"},
    )
    sa_token = sa_login.json()["access_token"]
    sa_headers = {"Authorization": f"Bearer {sa_token}"}

    pending_res = await async_client.get("/api/v1/attendance/pending-approvals", headers=sa_headers)
    assert pending_res.status_code == 200
    pending_items = pending_res.json()
    assert any(item["id"] == rec["id"] for item in pending_items)

    # Approve the check-in
    approve_res = await async_client.post(
        f"/api/v1/attendance/{rec['id']}/approve",
        headers=sa_headers,
    )
    assert approve_res.status_code == 200
    assert approve_res.json()["approval_status"] == "APPROVED"


@pytest.mark.asyncio
async def test_office_wifi_public_ip_checkin_does_not_require_approval(async_client: AsyncClient):
    """Scenario 1: Employee connects to office Wi-Fi; CF-Connecting-IP matches office WAN IP -> ON-NETWORK / APPROVED"""
    await seed_data()

    staff_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "staff1@example.com", "password": "Staff@123"},
    )
    staff_token = staff_login.json()["access_token"]
    staff_headers = {
        "Authorization": f"Bearer {staff_token}",
        "CF-Connecting-IP": "103.70.197.110",  # Office Public WAN IP
    }

    check_in_res = await async_client.post(
        "/api/v1/attendance/check-in",
        json={"note": "Working at office desk via allowed Wi-Fi"},
        headers=staff_headers,
    )
    assert check_in_res.status_code == 201
    rec = check_in_res.json()
    assert rec["requires_approval"] is False
    assert rec["approval_status"] == "APPROVED"
    assert rec["ip_address"] == "103.70.197.110"

    # Checkout
    await async_client.post(
        "/api/v1/attendance/check-out",
        json={"note": "Shift end"},
        headers=staff_headers,
    )


@pytest.mark.asyncio
async def test_personal_mobile_data_checkin_requires_approval(async_client: AsyncClient):
    """Scenario 2: Employee connects using cellular / mobile data -> OFF-NETWORK / PENDING"""
    await seed_data()

    staff_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "staff1@example.com", "password": "Staff@123"},
    )
    staff_token = staff_login.json()["access_token"]
    staff_headers = {
        "Authorization": f"Bearer {staff_token}",
        "CF-Connecting-IP": "49.37.10.25",  # Cellular / Mobile carrier public IP
    }

    check_in_res = await async_client.post(
        "/api/v1/attendance/check-in",
        json={
            "note": "Mobile data punch from road",
            "latitude": 9.9312,
            "longitude": 76.2673,
            "accuracy": 20.0,
        },
        headers=staff_headers,
    )
    assert check_in_res.status_code == 201
    rec = check_in_res.json()
    assert rec["requires_approval"] is True
    assert rec["approval_status"] == "PENDING"
    assert rec["ip_address"] == "49.37.10.25"

    # Checkout
    await async_client.post(
        "/api/v1/attendance/check-out",
        json={"note": "Checkout remote"},
        headers=staff_headers,
    )


@pytest.mark.asyncio
async def test_iphone_on_same_office_wifi_ipv6_is_approved(async_client: AsyncClient):
    """Real-world iPhone scenario: User device connects over IPv6 from the same office Wi-Fi -> ON-NETWORK / APPROVED"""
    await seed_data()

    staff_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "staff1@example.com", "password": "Staff@123"},
    )
    staff_token = staff_login.json()["access_token"]
    staff_headers = {
        "Authorization": f"Bearer {staff_token}",
        "CF-Connecting-IP": "2403:a080:836:e5e3:542:5a00:e437:d48b",  # iPhone Wi-Fi IPv6
    }

    check_in_res = await async_client.post(
        "/api/v1/attendance/check-in",
        json={"note": "iPhone office Wi-Fi checkin"},
        headers=staff_headers,
    )
    assert check_in_res.status_code == 201
    rec = check_in_res.json()
    assert rec["requires_approval"] is False
    assert rec["approval_status"] == "APPROVED"
    assert rec["ip_address"] == "2403:a080:836:e5e3:542:5a00:e437:d48b"

    # Checkout
    await async_client.post(
        "/api/v1/attendance/check-out",
        json={"note": "Checkout iPhone"},
        headers=staff_headers,
    )


@pytest.mark.asyncio
async def test_unauthorized_external_wifi_requires_approval(async_client: AsyncClient):
    """Scenario 3: Employee connects from home/cafe Wi-Fi (unauthorized public WAN) -> OFF-NETWORK / PENDING"""
    await seed_data()

    staff_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "staff1@example.com", "password": "Staff@123"},
    )
    staff_token = staff_login.json()["access_token"]
    staff_headers = {
        "Authorization": f"Bearer {staff_token}",
        "CF-Connecting-IP": "117.200.5.12",  # Home broadband ISP public IP
    }

    check_in_res = await async_client.post(
        "/api/v1/attendance/check-in",
        json={"note": "Working from cafe"},
        headers=staff_headers,
    )
    assert check_in_res.status_code == 201
    rec = check_in_res.json()
    assert rec["requires_approval"] is True
    assert rec["approval_status"] == "PENDING"
    assert rec["ip_address"] == "117.200.5.12"

    await async_client.post(
        "/api/v1/attendance/check-out",
        json={"note": "Leaving cafe"},
        headers=staff_headers,
    )


@pytest.mark.asyncio
async def test_localhost_ip_never_qualifies_as_office_network(async_client: AsyncClient):
    """Scenario 4: Localhost (127.0.0.1 / ::1) must NEVER qualify as an office network -> fails closed"""
    await seed_data()

    # Direct unit test of is_ip_in_network
    assert is_ip_in_network("127.0.0.1", "192.168.100.0/24") is False
    assert is_ip_in_network("127.0.0.1", "127.0.0.1, 192.168.100.0/24") is False
    assert is_ip_in_network("::1", "127.0.0.1, ::1, 192.168.100.0/24") is False
    assert is_ip_in_network("localhost", "192.168.100.0/24") is False

    # Check-in when headers resolve to loopback
    staff_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "staff1@example.com", "password": "Staff@123"},
    )
    staff_token = staff_login.json()["access_token"]
    staff_headers = {
        "Authorization": f"Bearer {staff_token}",
        # No proxy header provided -> resolves to loopback socket host
    }

    check_in_res = await async_client.post(
        "/api/v1/attendance/check-in",
        json={"note": "Loopback direct check-in"},
        headers=staff_headers,
    )
    assert check_in_res.status_code == 201
    rec = check_in_res.json()
    assert rec["requires_approval"] is True
    assert rec["approval_status"] == "PENDING"

    # Check out
    await async_client.post(
        "/api/v1/attendance/check-out",
        json={"note": "Checkout loopback"},
        headers=staff_headers,
    )


@pytest.mark.asyncio
async def test_payload_client_ip_spoof_attempt_is_ignored(async_client: AsyncClient):
    """Security: Client cannot spoof allowed IP via JSON body payload"""
    await seed_data()

    staff_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "staff1@example.com", "password": "Staff@123"},
    )
    staff_token = staff_login.json()["access_token"]
    staff_headers = {
        "Authorization": f"Bearer {staff_token}",
        "CF-Connecting-IP": "49.37.10.25",  # Actual mobile client IP
    }

    # Attempt to spoof office public IP in JSON payload
    check_in_res = await async_client.post(
        "/api/v1/attendance/check-in",
        json={
            "note": "Hacker attempt",
            "client_ip": "103.70.197.110",  # Fake payload override
        },
        headers=staff_headers,
    )
    assert check_in_res.status_code == 201
    rec = check_in_res.json()
    # Verification MUST use real network IP (49.37.10.25) and require approval!
    assert rec["requires_approval"] is True
    assert rec["approval_status"] == "PENDING"
    assert rec["ip_address"] == "49.37.10.25"


@pytest.mark.asyncio
async def test_ip_matching_rules_unit():
    """Unit tests for IP matching: CIDR, IPv6, missing/invalid IPs, and fail-closed security"""
    allowed_config = "192.168.100.0/24, 103.70.197.110, 2001:db8:abcd::/48"

    # 1. Valid matches
    assert is_ip_in_network("192.168.100.1", allowed_config) is True
    assert is_ip_in_network("192.168.100.254", allowed_config) is True
    assert is_ip_in_network("103.70.197.110", allowed_config) is True
    assert is_ip_in_network("2001:db8:abcd::1", allowed_config) is True
    assert is_ip_in_network("2001:db8:abcd:ffff::1", allowed_config) is True

    # 2. Non-matches (fail closed)
    assert is_ip_in_network("192.168.101.1", allowed_config) is False
    assert is_ip_in_network("103.70.197.111", allowed_config) is False
    assert is_ip_in_network("49.37.10.25", allowed_config) is False
    assert is_ip_in_network("2001:db8:9999::1", allowed_config) is False

    # 3. Missing / Malformed / Empty
    assert is_ip_in_network(None, allowed_config) is False
    assert is_ip_in_network("", allowed_config) is False
    assert is_ip_in_network("not-an-ip", allowed_config) is False
    assert is_ip_in_network("999.999.999.999", allowed_config) is False
    assert is_ip_in_network("0.0.0.0", allowed_config) is False

    # 4. Loopback never approved
    assert is_ip_in_network("127.0.0.1", allowed_config) is False
    assert is_ip_in_network("::1", allowed_config) is False
    assert is_ip_in_network("127.0.0.5", allowed_config) is False

    # 5. Clean IP utility tests
    assert clean_ip_str(None) is None
    assert clean_ip_str("") is None
    assert clean_ip_str("invalid") is None
    assert clean_ip_str("192.168.1.1:8080") == "192.168.1.1"
    assert clean_ip_str("[2001:db8::1]:443") == "2001:db8::1"
    assert clean_ip_str("::ffff:192.168.1.5") == "192.168.1.5"


@pytest.mark.asyncio
async def test_off_network_checkout_requires_approval_and_appears_in_approvals(async_client: AsyncClient):
    await seed_data()

    # Login as Staff 1
    staff_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "staff1@example.com", "password": "Staff@123"},
    )
    assert staff_login.status_code == 200
    staff_token = staff_login.json()["access_token"]
    on_network_headers = {
        "Authorization": f"Bearer {staff_token}",
        "CF-Connecting-IP": "103.70.197.110",  # Office Public WAN IP
    }
    off_network_headers = {
        "Authorization": f"Bearer {staff_token}",
        "CF-Connecting-IP": "10.0.0.88",  # Off-network IP
    }

    # 1. On-network check-in -> no approval required
    check_in_res = await async_client.post(
        "/api/v1/attendance/check-in",
        json={"note": "Morning office check-in"},
        headers=on_network_headers,
    )
    assert check_in_res.status_code == 201
    in_data = check_in_res.json()
    assert in_data["requires_approval"] is False
    assert in_data["approval_status"] == "APPROVED"

    # 2. Off-network check-out with GPS -> requires approval + appears in pending-approvals
    check_out_res = await async_client.post(
        "/api/v1/attendance/check-out",
        json={
            "note": "Checked out from client site",
            "latitude": 9.9312,
            "longitude": 76.2673,
            "accuracy": 12.5,
        },
        headers=off_network_headers,
    )
    assert check_out_res.status_code == 200, check_out_res.text
    out_data = check_out_res.json()
    assert out_data["checkout_requires_approval"] is True
    assert out_data["requires_approval"] is True
    assert out_data["approval_status"] == "PENDING"
    assert out_data["check_out_latitude"] == 9.9312
    assert out_data["check_out_longitude"] == 76.2673
    assert out_data["check_out_ip_address"] == "10.0.0.88"

    # 3. Super Admin sees it in /pending-approvals and can approve it
    sa_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "superadmin@example.com", "password": "SuperAdmin@123"},
    )
    sa_headers = {"Authorization": f"Bearer {sa_login.json()['access_token']}"}

    pending_res = await async_client.get("/api/v1/attendance/pending-approvals", headers=sa_headers)
    assert pending_res.status_code == 200
    pending_ids = [r["id"] for r in pending_res.json()]
    assert out_data["id"] in pending_ids

    approve_res = await async_client.post(
        f"/api/v1/attendance/{out_data['id']}/approve",
        headers=sa_headers,
    )
    assert approve_res.status_code == 200
    approved = approve_res.json()
    assert approved["approval_status"] == "APPROVED"
    assert approved["requires_approval"] is False
    assert approved["checkout_requires_approval"] is False


@pytest.mark.asyncio
async def test_missed_checkout_overtime_approval_rejection_and_midnight_close(async_client: AsyncClient):
    from datetime import datetime, timedelta
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.models.attendance import Attendance
    from app.services.attendance_service import AttendanceService

    await seed_data()

    # 1. Login as Staff 1 (on-network) and Super Admin
    staff_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "staff1@example.com", "password": "Staff@123"},
    )
    assert staff_login.status_code == 200
    staff_headers = {
        "Authorization": f"Bearer {staff_login.json()['access_token']}",
        "CF-Connecting-IP": "103.70.197.110",
    }
    staff_id = staff_login.json()["user"]["id"]

    sa_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "superadmin@example.com", "password": "SuperAdmin@123"},
    )
    sa_headers = {"Authorization": f"Bearer {sa_login.json()['access_token']}"}

    # Check in
    in_res = await async_client.post(
        "/api/v1/attendance/check-in",
        json={"note": "Morning shift"},
        headers=staff_headers,
    )
    assert in_res.status_code == 201
    att_id = in_res.json()["id"]

    # Set schedule_check_out to "09:00" and simulate current time 11:30 on att.date
    async with AsyncSessionLocal() as session:
        att = (await session.execute(select(Attendance).where(Attendance.id == att_id))).scalar_one()
        att.schedule_check_out = "09:00"
        await session.commit()
        local_tz = datetime.now().astimezone().tzinfo
        d = datetime.strptime(att.date, "%Y-%m-%d").date()
        sim_now = datetime(d.year, d.month, d.day, 11, 30, 0, tzinfo=local_tz)
        res = await AttendanceService.process_missed_checkouts(session, now_local=sim_now)
        assert res["overtime_requested"] == 1

    # Verify it appears in /pending-overtime for Super Admin
    pending_ot = await async_client.get("/api/v1/attendance/pending-overtime", headers=sa_headers)
    assert pending_ot.status_code == 200
    assert any(r["id"] == att_id for r in pending_ot.json())

    # Approve overtime
    app_ot = await async_client.post(f"/api/v1/attendance/{att_id}/overtime/approve", headers=sa_headers)
    assert app_ot.status_code == 200
    assert app_ot.json()["overtime_status"] == "APPROVED"

    # Now user checks out -> overtime_hours calculated if past 09:00
    out_res = await async_client.post(
        "/api/v1/attendance/check-out",
        json={"note": "Finished overtime"},
        headers=staff_headers,
    )
    assert out_res.status_code == 200
    assert out_res.json()["overtime_status"] == "APPROVED"
    assert out_res.json()["overtime_hours"] >= 0.0

    # Test Rejection flow on Staff 2:
    staff2_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "staff2@example.com", "password": "Staff@123"},
    )
    staff2_headers = {
        "Authorization": f"Bearer {staff2_login.json()['access_token']}",
        "CF-Connecting-IP": "103.70.197.110",
    }
    in2_res = await async_client.post("/api/v1/attendance/check-in", json={}, headers=staff2_headers)
    assert in2_res.status_code == 201
    att2_id = in2_res.json()["id"]

    async with AsyncSessionLocal() as session:
        att2 = (await session.execute(select(Attendance).where(Attendance.id == att2_id))).scalar_one()
        att2.schedule_check_out = "18:00"
        await session.commit()
        local_tz = datetime.now().astimezone().tzinfo
        d2 = datetime.strptime(att2.date, "%Y-%m-%d").date()
        sim_now2 = datetime(d2.year, d2.month, d2.day, 19, 15, 0, tzinfo=local_tz)
        await AttendanceService.process_missed_checkouts(session, now_local=sim_now2)

    rej_ot = await async_client.post(
        f"/api/v1/attendance/{att2_id}/overtime/reject",
        json={"reason": "No overtime authorized"},
        headers=sa_headers,
    )
    assert rej_ot.status_code == 200
    rej_data = rej_ot.json()
    assert rej_data["overtime_status"] == "REJECTED"
    assert rej_data["overtime_hours"] == 0.0
    assert rej_data["check_out_time"] is not None

    # Test Midnight auto-checkout: simulate next day 00:05 on an open attendance
    async with AsyncSessionLocal() as session:
        att2 = (await session.execute(select(Attendance).where(Attendance.id == att2_id))).scalar_one()
        att2.check_out_time = None
        att2.overtime_status = "PENDING"
        await session.commit()
        local_tz = datetime.now().astimezone().tzinfo
        d2 = datetime.strptime(att2.date, "%Y-%m-%d").date()
        next_day_midnight = datetime(d2.year, d2.month, d2.day, 0, 5, 0, tzinfo=local_tz) + timedelta(days=1)
        mid_res = await AttendanceService.process_missed_checkouts(session, now_local=next_day_midnight)
        assert mid_res["auto_closed"] >= 1
        await session.refresh(att2)
        assert att2.check_out_time is not None
        assert att2.overtime_hours == 0.0
        assert att2.overtime_status == "AUTO_CLOSED"


@pytest.mark.asyncio
async def test_gps_required_mock_blocked_reject_marks_leave_and_early_overtime(async_client: AsyncClient):
    from datetime import datetime, timedelta
    await seed_data()

    sa_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "superadmin@example.com", "password": "SuperAdmin@123"},
    )
    sa_headers = {"Authorization": f"Bearer {sa_login.json()['access_token']}"}

    # 1. Create a user with calculate_early_overtime=False (default) and another with True
    u1_res = await async_client.post(
        "/api/v1/users/",
        json={
            "email": "early_off@example.com",
            "full_name": "Early OT Off",
            "password": "Password123!",
            "role": "STAFF",
            "check_in_time": "23:59",
            "check_out_time": "23:59",
        },
        headers=sa_headers,
    )
    assert u1_res.status_code == 201
    assert u1_res.json()["calculate_early_overtime"] is False

    u2_res = await async_client.post(
        "/api/v1/users/",
        json={
            "email": "early_on@example.com",
            "full_name": "Early OT On",
            "password": "Password123!",
            "role": "STAFF",
            "check_in_time": "23:59",
            "check_out_time": "23:59",
            "calculate_early_overtime": True,
        },
        headers=sa_headers,
    )
    assert u2_res.status_code == 201
    assert u2_res.json()["calculate_early_overtime"] is True
    u2_id = u2_res.json()["id"]

    u1_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "early_off@example.com", "password": "Password123!"},
    )
    u1_off_net = {
        "Authorization": f"Bearer {u1_login.json()['access_token']}",
        "CF-Connecting-IP": "10.0.0.99",
    }
    u1_on_net = {
        "Authorization": f"Bearer {u1_login.json()['access_token']}",
        "CF-Connecting-IP": "103.70.197.110",
    }

    # 2. Off-network check-in without GPS -> 400
    no_gps = await async_client.post("/api/v1/attendance/check-in", json={}, headers=u1_off_net)
    assert no_gps.status_code == 400

    # 3. Mock location check-in -> 403
    mock_res = await async_client.post(
        "/api/v1/attendance/check-in",
        json={"latitude": 10.0, "longitude": 76.0, "accuracy": 10.0, "is_mock_location": True, "mock_reason": "Spoofed"},
        headers=u1_off_net,
    )
    assert mock_res.status_code == 403

    # 4. Off-network check-in with valid GPS -> 201 PENDING, then Admin rejects -> marked ON_LEAVE & checked out & blocked from re-checkin
    ok_off = await async_client.post(
        "/api/v1/attendance/check-in",
        json={"latitude": 10.0, "longitude": 76.0, "accuracy": 15.0},
        headers=u1_off_net,
    )
    assert ok_off.status_code == 201
    att1_id = ok_off.json()["id"]

    rej_res = await async_client.post(
        f"/api/v1/attendance/{att1_id}/reject",
        json={"reason": "Not at client site"},
        headers=sa_headers,
    )
    assert rej_res.status_code == 200
    assert rej_res.json()["status"] == "ON_LEAVE"
    assert rej_res.json()["check_out_time"] is not None

    re_in = await async_client.post("/api/v1/attendance/check-in", json={}, headers=u1_on_net)
    assert re_in.status_code == 403

    # 5. Early check-in overtime when calculate_early_overtime=True, then mark leave -> auto checkout + check_in_time removed + login blocked
    u2_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "early_on@example.com", "password": "Password123!"},
    )
    u2_on_net = {
        "Authorization": f"Bearer {u2_login.json()['access_token']}",
        "CF-Connecting-IP": "103.70.197.110",
    }
    u2_in = await async_client.post("/api/v1/attendance/check-in", json={}, headers=u2_on_net)
    assert u2_in.status_code == 201
    assert u2_in.json()["early_overtime_hours"] >= 0.0

    today_str = datetime.now().astimezone().strftime("%Y-%m-%d")
    leave_res = await async_client.post(
        f"/api/v1/users/{u2_id}/leave",
        json={"is_on_leave": True, "leave_date": today_str, "leave_reason": "Emergency"},
        headers=sa_headers,
    )
    assert leave_res.status_code == 200

    # Users on leave can still log in, but check-in is blocked
    allowed_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "early_on@example.com", "password": "Password123!"},
    )
    assert allowed_login.status_code == 200
    u2_leave_headers = {
        "Authorization": f"Bearer {allowed_login.json()['access_token']}",
        "CF-Connecting-IP": "103.70.197.110",
    }
    blocked_checkin = await async_client.post(
        "/api/v1/attendance/check-in",
        json={},
        headers=u2_leave_headers,
    )
    assert blocked_checkin.status_code == 403


@pytest.mark.asyncio
async def test_checkin_qr_daily_permanent_regenerate_and_scan(async_client: AsyncClient):
    sa_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "superadmin@example.com", "password": "SuperAdmin@123"},
    )
    assert sa_login.status_code == 200
    sa_headers = {"Authorization": f"Bearer {sa_login.json()['access_token']}"}

    # Create a staff user for QR check-in
    staff_res = await async_client.post(
        "/api/v1/users",
        json={
            "email": "qrstaff@example.com",
            "full_name": "QR Staff",
            "password": "Password123!",
            "role": "STAFF",
        },
        headers=sa_headers,
    )
    assert staff_res.status_code == 201

    staff_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "qrstaff@example.com", "password": "Password123!"},
    )
    assert staff_login.status_code == 200
    staff_headers = {"Authorization": f"Bearer {staff_login.json()['access_token']}"}

    # Non-admin users cannot view or manage QR codes
    assert (await async_client.get("/api/v1/attendance/qr", headers=staff_headers)).status_code == 403
    assert (
        await async_client.put(
            "/api/v1/attendance/qr/mode",
            json={"qr_mode": "PERMANENT"},
            headers=staff_headers,
        )
    ).status_code == 403
    assert (
        await async_client.post(
            "/api/v1/attendance/qr/regenerate",
            json={},
            headers=staff_headers,
        )
    ).status_code == 403

    # Super Admin gets or creates QR config (defaults to DAILY)
    qr_get = await async_client.get("/api/v1/attendance/qr", headers=sa_headers)
    assert qr_get.status_code == 200
    qr_data = qr_get.json()
    assert qr_data["qr_mode"] == "DAILY"
    first_token = qr_data["token"]
    assert first_token

    # Toggle to PERMANENT
    qr_perm = await async_client.put(
        "/api/v1/attendance/qr/mode",
        json={"qr_mode": "PERMANENT"},
        headers=sa_headers,
    )
    assert qr_perm.status_code == 200
    assert qr_perm.json()["qr_mode"] == "PERMANENT"

    # Regenerate QR code -> old token immediately invalidated
    qr_regen = await async_client.post(
        "/api/v1/attendance/qr/regenerate",
        json={},
        headers=sa_headers,
    )
    assert qr_regen.status_code == 200
    new_token = qr_regen.json()["token"]
    assert new_token
    assert new_token != first_token

    # Old QR token is rejected
    old_scan = await async_client.post(
        "/api/v1/attendance/qr/check-in",
        json={"qr_token": first_token},
        headers=staff_headers,
    )
    assert old_scan.status_code == 400

    # New QR token (even passed as URL) checks in successfully without off-network rejection
    good_scan = await async_client.post(
        "/api/v1/attendance/qr/check-in",
        json={"qr_token": f"https://app.littad.test/attendance?qr={new_token}"},
        headers=staff_headers,
    )
    assert good_scan.status_code == 201
    assert good_scan.json()["approval_status"] == "APPROVED"
