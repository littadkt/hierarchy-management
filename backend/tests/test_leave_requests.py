import pytest
from httpx import AsyncClient
from app.db.seed_demo_data import seed_data


@pytest.mark.asyncio
async def test_leave_request_workflow_for_users_and_admins(async_client: AsyncClient):
    await seed_data()

    # 1. Login as Staff 1 (Kochi branch)
    staff_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "staff1@example.com", "password": "Staff@123"},
    )
    assert staff_login.status_code == 200
    staff_headers = {"Authorization": f"Bearer {staff_login.json()['access_token']}"}

    # 2. Staff submits a leave request with date and description
    create_res = await async_client.post(
        "/api/v1/leave-requests/",
        json={
            "leave_date": "2026-12-20",
            "description": "Family function out of town",
            "is_paid_leave": True,
        },
        headers=staff_headers,
    )
    assert create_res.status_code == 201, create_res.text
    lr = create_res.json()
    assert lr["leave_date"] == "2026-12-20"
    assert lr["description"] == "Family function out of town"
    assert lr["is_paid_leave"] is True
    assert lr["status"] == "PENDING"
    lr_id = lr["id"]

    # 3. Staff can view their own leave requests, but cannot access /pending
    my_res = await async_client.get("/api/v1/leave-requests/my", headers=staff_headers)
    assert my_res.status_code == 200
    assert any(r["id"] == lr_id for r in my_res.json())

    forbidden_pending = await async_client.get("/api/v1/leave-requests/pending", headers=staff_headers)
    assert forbidden_pending.status_code == 403

    # 4. Login as Super Admin -> sees pending request and approves it
    sa_login = await async_client.post(
        "/api/v1/auth/login",
        data={"username": "superadmin@example.com", "password": "SuperAdmin@123"},
    )
    sa_headers = {"Authorization": f"Bearer {sa_login.json()['access_token']}"}

    pending_res = await async_client.get("/api/v1/leave-requests/pending", headers=sa_headers)
    assert pending_res.status_code == 200
    assert any(r["id"] == lr_id for r in pending_res.json())

    approve_res = await async_client.post(
        f"/api/v1/leave-requests/{lr_id}/approve",
        headers=sa_headers,
    )
    assert approve_res.status_code == 200, approve_res.text
    assert approve_res.json()["status"] == "APPROVED"

    # 5. Staff submits another leave request -> Admin/Super Admin rejects it
    create2_res = await async_client.post(
        "/api/v1/leave-requests/",
        json={
            "leave_date": "2026-12-21",
            "description": "Personal errand",
            "is_paid_leave": False,
        },
        headers=staff_headers,
    )
    assert create2_res.status_code == 201
    lr2_id = create2_res.json()["id"]

    reject_res = await async_client.post(
        f"/api/v1/leave-requests/{lr2_id}/reject",
        json={"reason": "Critical release day"},
        headers=sa_headers,
    )
    assert reject_res.status_code == 200
    assert reject_res.json()["status"] == "REJECTED"
    assert reject_res.json()["rejection_reason"] == "Critical release day"
