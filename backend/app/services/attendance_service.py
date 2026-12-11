from datetime import datetime, timezone
import io
import ipaddress
import logging
import secrets
import socket
from urllib.parse import parse_qs, urlparse
from typing import Any, List, Optional, Tuple, cast
import uuid
from fastapi import HTTPException, status
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy import and_, desc, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.core.broadcaster import broadcaster
from app.core.config import settings
from app.models.attendance import Attendance, AttendanceStatus
from app.models.branch import Branch
from app.models.checkin_qr import CheckinQrConfig
from app.models.user import Role, User
from app.schemas.attendance import (
    AttendanceOut,
    AttendanceReportResponse,
    AttendanceReportSummary,
    AttendanceTodayStatus,
)
from app.schemas.schedule import BufferStatusOut

logger = logging.getLogger(__name__)


def get_host_lan_ips() -> List[str]:
    """Retrieve host machine's active non-loopback network IPv4 addresses and global IPv6 prefixes."""
    host_ips: List[str] = []
    try:
        hostname = socket.gethostname()
        for item in socket.getaddrinfo(hostname, None):
            ip_candidate = item[4][0]
            try:
                ip_obj = ipaddress.ip_address(ip_candidate)
                if ip_obj.is_loopback:
                    continue
                if isinstance(ip_obj, ipaddress.IPv4Address) and not ip_candidate.startswith("127."):
                    if ip_candidate not in host_ips:
                        host_ips.append(ip_candidate)
                elif isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.is_global and not ip_obj.is_loopback:
                    net_desc = f"{ipaddress.ip_network(f'{ip_candidate}/64', strict=False)}"
                    if net_desc not in host_ips:
                        host_ips.append(net_desc)
            except ValueError:
                continue
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        routed = s.getsockname()[0]
        s.close()
        if routed and routed not in host_ips and not routed.startswith("127."):
            host_ips.append(routed)
    except Exception:
        pass
    return host_ips


def get_host_ipv6_prefixes() -> List[Any]:
    """Retrieve host machine's active global IPv6 delegated /64 subnets."""
    prefixes: List[Any] = []
    try:
        hostname = socket.gethostname()
        for item in socket.getaddrinfo(hostname, None):
            ip_str = item[4][0]
            try:
                ip_obj = ipaddress.ip_address(ip_str)
                if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.is_global and not ip_obj.is_loopback:
                    net_64 = ipaddress.ip_network(f"{ip_str}/64", strict=False)
                    if net_64 not in prefixes:
                        prefixes.append(net_64)
            except ValueError:
                continue
    except Exception:
        pass
    return prefixes


def parse_clean_ip(ip_str: Optional[str]) -> Optional[Any]:
    """Parse and clean an IP address, handling ports, brackets, and IPv4-mapped IPv6."""
    if not ip_str:
        return None
    clean = str(ip_str).strip()
    if clean.startswith("["):
        end_b = clean.find("]")
        if end_b != -1:
            clean = clean[1:end_b].strip()
    elif clean.count(":") == 1 and "." in clean:
        clean = clean.split(":")[0].strip()

    if clean.lower().startswith("::ffff:") and "." in clean:
        clean = clean[7:].strip()

    try:
        parsed = ipaddress.ip_address(clean)
        if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped:
            parsed = parsed.ipv4_mapped
        return parsed
    except (ValueError, TypeError):
        return None


def is_ip_in_network(client_ip: Optional[str], allowed_str: Optional[str]) -> bool:
    """
    Check if client_ip matches any authorized office network IP or CIDR block in allowed_str.
    allowed_str can be comma-, semicolon-, or newline-delimited.
    Correctly handles IPv4, IPv6, ports, brackets, and IPv4-mapped IPv6 (::ffff:x.x.x.x).

    Security Rules:
    1. Loopback addresses (127.0.0.1, ::1, localhost) and unspecified (0.0.0.0) NEVER qualify
       as an authorized office network. Network verification FAILS CLOSED.
    2. Missing, empty, or malformed visitor IP strings NEVER receive automatic on-network approval.
    3. Loopback entries inadvertently placed in allowed_str are filtered out and ignored.
    4. Supports exact IPv4/IPv6 addresses and CIDR subnets (e.g. 192.168.100.0/24, 103.70.197.110/32, 2403:a080:836:e5e3::/64).
    5. Recognizes client devices accessing from the same office Wi-Fi network:
       - For IPv6: Device and host share the office router's delegated /64 IPv6 prefix.
       - For IPv4: Client visitor IP matches the host router's active public WAN IP.
    """
    if not client_ip or not allowed_str:
        return False

    c_ip = parse_clean_ip(client_ip)
    if not c_ip:
        return False

    # Security: Localhost loopback addresses (127.0.0.1, ::1) or unspecified addresses
    # must NEVER be approved as office attendance networks!
    if c_ip.is_loopback or c_ip.is_unspecified:
        return False

    entries = [
        e.strip()
        for e in allowed_str.replace(";", ",").replace("\n", ",").split(",")
        if e.strip()
    ]

    # 1. Direct match check against configured allowed IPs / CIDR subnets (IPv4 or IPv6)
    for entry in entries:
        clean_entry = entry.strip()
        if not clean_entry:
            continue

        # Ignore wildcard asterisks or loopback addresses in allowlist
        if clean_entry in ("*", "localhost", "127.0.0.1", "::1", "127.0.0.0/8"):
            continue

        if clean_entry.lower().startswith("::ffff:") and "." in clean_entry:
            clean_entry = clean_entry[7:].strip()

        try:
            net = ipaddress.ip_network(clean_entry, strict=False)
            if net.is_loopback or net.is_unspecified:
                continue

            if c_ip.version == net.version and c_ip in net:
                return True
        except (ValueError, TypeError):
            continue

    # 2. Host Network Subnet Match (IPv6 /64 delegated prefix or IPv4 WAN IP)
    # When employees connect from the office Wi-Fi router to the Cloudflare Tunnel public domain:
    # A) In IPv6 (no NAT): All devices on the office Wi-Fi router share the same /64 delegated prefix.
    # B) In IPv4 (NAT): All devices on the office Wi-Fi router share the same public WAN IP.
    try:
        # IPv6: Verify if visitor's IPv6 address belongs to the host machine's active global /64 prefix
        if isinstance(c_ip, ipaddress.IPv6Address) and c_ip.is_global:
            for host_prefix in get_host_ipv6_prefixes():
                if c_ip in host_prefix:
                    return True

        # IPv4: Verify if visitor's IPv4 matches host server's public WAN IP
        from app.core.ip_utils import get_server_public_ip
        server_wan_ip = get_server_public_ip()
        if server_wan_ip:
            parsed_wan = parse_clean_ip(server_wan_ip)
            if parsed_wan and not parsed_wan.is_loopback and not parsed_wan.is_private and c_ip == parsed_wan:
                return True
    except Exception as ex:
        logger.debug(f"Failed host network check: {ex}")

    return False


def log_attendance_event(
    event_type: str,
    user: User,
    ip_address: Optional[str],
    details: dict,
) -> None:
    """Print high-visibility console log and logger.info for attendance events."""
    host_lan_ips = get_host_lan_ips()
    try:
        from app.core.ip_utils import get_server_public_ip
        host_wan_ip = get_server_public_ip()
    except Exception:
        host_wan_ip = None

    now_str = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
    role_str = user.role.value if hasattr(user.role, "value") else str(user.role)
    wan_display = f" | Server Public WAN IP: {host_wan_ip}" if host_wan_ip else ""
    banner = [
        "=" * 80,
        f"📍 [{event_type}] {now_str}",
        f"   User: '{user.full_name}' ({user.email}) | Role: {role_str}",
        f"   Branch: {user.branch or 'General'} | Department: {user.department or 'General'}",
        f"   Client IP: {ip_address or 'Unknown'} | Server Host LAN IP(s): {host_lan_ips}{wan_display}",
    ]
    for k, v in details.items():
        banner.append(f"   {k}: {v}")
    banner.append("=" * 80)
    banner_str = "\n".join(banner)
    print(banner_str, flush=True)
    logger.info(banner_str)


class AttendanceService:
    @staticmethod
    def get_today_date_str() -> str:
        return datetime.now().astimezone().strftime("%Y-%m-%d")

    @staticmethod
    async def get_user_buffer_status(
        session: AsyncSession,
        user: User,
        date_str: Optional[str] = None,
    ) -> BufferStatusOut:
        today = date_str or AttendanceService.get_today_date_str()
        current_month_prefix = today[:7]  # YYYY-MM

        # Load user with schedule if not loaded
        u_stmt = select(User).options(selectinload(User.schedule)).where(User.id == user.id)
        u_loaded = (await session.execute(u_stmt)).scalar_one_or_none() or user

        scheduled_check_in = u_loaded.check_in_time or (
            u_loaded.schedule.check_in_time if u_loaded.schedule else None
        )
        scheduled_check_out = u_loaded.check_out_time or (
            u_loaded.schedule.check_out_time if u_loaded.schedule else None
        )
        buffer_minutes = u_loaded.schedule.buffer_minutes if u_loaded.schedule else 10
        monthly_limit = u_loaded.schedule.monthly_buffer_limit if u_loaded.schedule else 3
        schedule_name = u_loaded.schedule.name if u_loaded.schedule else None

        # Count days where grace buffer was used in this calendar month
        count_stmt = (
            select(func.count(Attendance.id))
            .where(
                Attendance.user_id == user.id,
                Attendance.date.startswith(current_month_prefix),
                Attendance.is_buffer_used == True,
            )
        )
        used_count = (await session.execute(count_stmt)).scalar_one() or 0
        remaining = max(0, monthly_limit - used_count)

        try:
            month_d = datetime.strptime(today, "%Y-%m-%d")
            month_name = month_d.strftime("%B %Y")
        except Exception:
            month_name = current_month_prefix

        return BufferStatusOut(
            buffer_days_used=used_count,
            monthly_limit=monthly_limit,
            buffer_minutes=buffer_minutes,
            remaining_days=remaining,
            scheduled_check_in=scheduled_check_in,
            scheduled_check_out=scheduled_check_out,
            schedule_name=schedule_name,
            month_name=month_name,
        )

    @staticmethod
    async def get_today_status(
        session: AsyncSession, user_id: uuid.UUID
    ) -> AttendanceTodayStatus:
        today = AttendanceService.get_today_date_str()
        stmt = (
            select(Attendance)
            .options(selectinload(Attendance.user))
            .where(Attendance.user_id == user_id, Attendance.date == today)
        )
        record = (await session.execute(stmt)).scalar_one_or_none()

        u_stmt = select(User).options(selectinload(User.schedule)).where(User.id == user_id)
        u_loaded = (await session.execute(u_stmt)).scalar_one_or_none()

        buffer_status = None
        scheduled_in = None
        scheduled_out = None
        if u_loaded:
            buffer_status = await AttendanceService.get_user_buffer_status(session, u_loaded, today)
            scheduled_in = buffer_status.scheduled_check_in
            scheduled_out = buffer_status.scheduled_check_out

        if not record:
            return AttendanceTodayStatus(
                is_checked_in=False,
                is_checked_out=False,
                record=None,
                worked_seconds=0,
                buffer_status=buffer_status,
                scheduled_check_in=scheduled_in,
                scheduled_check_out=scheduled_out,
            )

        now = datetime.now(timezone.utc)
        if not record.check_in_time:
            worked = 0
        elif record.check_out_time:
            worked = max(0, int((record.check_out_time - record.check_in_time).total_seconds()))
        else:
            worked = max(0, int((now - record.check_in_time).total_seconds()))

        return AttendanceTodayStatus(
            is_checked_in=bool(record.check_in_time),
            is_checked_out=record.check_out_time is not None,
            record=AttendanceOut.model_validate(record),
            worked_seconds=worked,
            buffer_status=buffer_status,
            scheduled_check_in=scheduled_in,
            scheduled_check_out=scheduled_out,
        )

    @staticmethod
    async def _evaluate_network_restriction(
        session: AsyncSession,
        user: User,
        ip_address: Optional[str] = None,
        wifi_ssid: Optional[str] = None,
    ) -> tuple[bool, Optional[str], Optional[str]]:
        """Check branch or global Wi-Fi/IP restriction; returns (requires_approval, effective_ips, effective_ssid)."""
        effective_allowed_ips = settings.ALLOWED_WIFI_IPS
        effective_ssid = settings.ALLOWED_WIFI_SSID

        if user.branch:
            b_stmt = select(Branch).where(func.lower(Branch.name) == user.branch.strip().lower())
            branch = (await session.execute(b_stmt)).scalar_one_or_none()
            if branch:
                if branch.allowed_wifi_ips and branch.allowed_wifi_ips.strip():
                    effective_allowed_ips = branch.allowed_wifi_ips.strip()
                if branch.wifi_ssid and branch.wifi_ssid.strip():
                    effective_ssid = branch.wifi_ssid.strip()

        requires_approval = False
        if effective_allowed_ips or effective_ssid:
            is_matched = False
            if effective_allowed_ips and is_ip_in_network(ip_address, effective_allowed_ips):
                is_matched = True
            if effective_ssid and wifi_ssid and effective_ssid.strip().lower() == wifi_ssid.strip().lower():
                is_matched = True
            if not is_matched:
                requires_approval = True

        return requires_approval, effective_allowed_ips, effective_ssid

    @staticmethod
    async def _dispatch_off_network_approval_notifications(
        session: AsyncSession,
        user: User,
        record: Attendance,
        punch_type: str,
        ip_address: Optional[str] = None,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
    ) -> None:
        """Notify supervisors and broadcast when an off-network check-in or check-out requires approval."""
        try:
            from app.services.notification_service import NotificationService
            user_branch_clean = user.branch.strip().lower() if user.branch and user.branch.strip() else None
            user_dept_clean = user.department.strip().lower() if user.department and user.department.strip() else None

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

            in_charge_conds = []
            if user_branch_clean:
                in_charge_conds.append(func.lower(func.trim(User.branch)) == user_branch_clean)
            if user_dept_clean:
                in_charge_conds.append(func.lower(func.trim(User.department)) == user_dept_clean)
            if user.reports_to_id:
                in_charge_conds.append(User.id == user.reports_to_id)
            if in_charge_conds:
                notif_conditions.append(and_(User.role == Role.IN_CHARGE, or_(*in_charge_conds)))

            tl_conds = []
            if user.reports_to_id:
                tl_conds.append(User.id == user.reports_to_id)
            if user_dept_clean:
                tl_conds.append(func.lower(func.trim(User.department)) == user_dept_clean)
            if tl_conds:
                notif_conditions.append(and_(User.role == Role.TEAM_LEADER, or_(*tl_conds)))

            admin_stmt = select(User).where(
                or_(*notif_conditions),
                User.is_active == True,
                User.id != user.id,
            )
            admins = (await session.execute(admin_stmt)).scalars().all()
            gps_info = f"GPS: Lat {latitude:.5f}, Lng {longitude:.5f}" if latitude and longitude else "GPS not provided"
            is_checkout = punch_type == "CHECK_OUT"
            notif_title = "Check-out Approval Requested" if is_checkout else "Check-in Approval Requested"
            action_verb = "checked out" if is_checkout else "checked in"
            notif_msg = f"{user.full_name} ({user.branch or 'General'}) {action_verb} outside office Wi-Fi (IP: {ip_address or 'Unknown'}). {gps_info}. Approval required."

            for adm in admins:
                try:
                    await NotificationService.create(
                        session=session,
                        user_id=adm.id,
                        title=notif_title,
                        message=notif_msg,
                        notification_type="CHECKIN_APPROVAL_REQUEST",
                        link="/approvals?tab=checkins",
                    )
                except Exception as ex:
                    logger.error(f"Failed to deliver {action_verb} notification to admin {adm.id}: {ex}")

            await broadcaster.broadcast(
                "CHECKIN_APPROVAL_REQUESTED",
                {
                    "attendance_id": str(record.id),
                    "user_id": str(user.id),
                    "user_name": user.full_name,
                    "date": record.date,
                    "punch_type": punch_type,
                    "latitude": latitude,
                    "longitude": longitude,
                    "ip_address": ip_address,
                    "branch": user.branch,
                },
            )
        except Exception as ex:
            logger.error(f"Failed to broadcast {punch_type} approval request: {ex}")

    @staticmethod
    async def check_in(
        session: AsyncSession,
        user: User,
        note: Optional[str] = None,
        ip_address: Optional[str] = None,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
        accuracy: Optional[float] = None,
        wifi_ssid: Optional[str] = None,
        is_mock_location: bool = False,
        mock_reason: Optional[str] = None,
        speed: Optional[float] = None,
        qr_verified: bool = False,
    ) -> Attendance:
        today = AttendanceService.get_today_date_str()
        now_utc = datetime.now(timezone.utc)
        now_local = datetime.now().astimezone()

        # 1. Block check-in if user is marked on leave for today
        if user.is_on_leave and (not user.leave_date or user.leave_date == today):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are marked on leave today and cannot check in.",
            )

        # 2. Block mock / spoofed GPS locations
        if is_mock_location:
            logger.warning(f"Blocked mock-location check-in for user {user.email}: {mock_reason}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Check-in blocked: Mock or spoofed location detected ({mock_reason or 'spoofed GPS'}). Please disable any mock location apps or extensions.",
            )
        if latitude is not None and longitude is not None:
            if (latitude == 0.0 and longitude == 0.0) or abs(latitude) > 90 or abs(longitude) > 180:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Check-in blocked: Invalid GPS coordinates detected.",
                )
            if accuracy is not None and accuracy <= 0:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Check-in blocked: Invalid GPS accuracy (mock location suspected).",
                )
            if speed is not None and speed > 150:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Check-in blocked: Unrealistic movement speed (mock location suspected).",
                )

        if qr_verified:
            requires_approval = False
            effective_allowed_ips = None
            effective_ssid = None
            approval_status = "APPROVED"
        else:
            requires_approval, effective_allowed_ips, effective_ssid = (
                await AttendanceService._evaluate_network_restriction(
                    session, user, ip_address=ip_address, wifi_ssid=wifi_ssid
                )
            )
            approval_status = "PENDING" if requires_approval else "APPROVED"

        # 3. Require GPS location when checking in from outside the allowed Wi-Fi network
        if requires_approval and (latitude is None or longitude is None):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="GPS location is required when checking in outside the office Wi-Fi network. Please turn on location/GPS and allow location access.",
            )

        stmt = (
            select(Attendance)
            .options(selectinload(Attendance.user), selectinload(Attendance.approved_by))
            .where(Attendance.user_id == user.id, Attendance.date == today)
        )
        record = (await session.execute(stmt)).scalar_one_or_none()

        if record:
            if record.status in (AttendanceStatus.ON_LEAVE, AttendanceStatus.PAID_LEAVE) or record.approval_status == "REJECTED":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Your check-in was rejected or you are marked on leave for today, so you cannot check in.",
                )
            if record.check_out_time is None and record.check_in_time is not None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"You are already checked in today at {record.check_in_time.astimezone().strftime('%I:%M %p')}.",
                )
            # Re-opening / Resuming attendance session
            record.check_out_time = None
            record.requires_approval = requires_approval
            record.approval_status = approval_status
            if requires_approval:
                gps_desc = f"GPS: ({latitude:.5f}, {longitude:.5f})" if latitude and longitude else "GPS unavailable"
                resumed_note = f"Resumed off-network check-in (IP: {ip_address or 'Unknown'}, {gps_desc}). Awaiting Admin Approval."
                combined_note = (
                    f"{record.check_in_note} | {resumed_note}"
                    if record.check_in_note
                    else resumed_note
                )
                record.check_in_note = combined_note[-250:] if len(combined_note) > 250 else combined_note
            elif note:
                combined_note = (
                    f"{record.check_in_note} | Resumed: {note.strip()}"
                    if record.check_in_note
                    else note.strip()
                )
                record.check_in_note = combined_note[-250:] if len(combined_note) > 250 else combined_note
            if latitude is not None:
                record.latitude = latitude
            if longitude is not None:
                record.longitude = longitude
            if accuracy is not None:
                record.accuracy = accuracy
            if wifi_ssid is not None:
                record.wifi_ssid = wifi_ssid
            if ip_address is not None:
                record.ip_address = ip_address
            record.updated_at = now_utc
            await session.commit()
            await session.refresh(record)
        else:
            # First check-in of the day: evaluate schedule and grace buffer
            u_stmt = select(User).options(selectinload(User.schedule)).where(User.id == user.id)
            u_loaded = (await session.execute(u_stmt)).scalar_one_or_none() or user

            sched_in = u_loaded.check_in_time or (
                u_loaded.schedule.check_in_time if u_loaded.schedule else None
            )
            sched_out = u_loaded.check_out_time or (
                u_loaded.schedule.check_out_time if u_loaded.schedule else None
            )
            buffer_mins = u_loaded.schedule.buffer_minutes if u_loaded.schedule else 10
            monthly_limit = u_loaded.schedule.monthly_buffer_limit if u_loaded.schedule else 3

            is_buffer_used = False
            is_late = False
            late_minutes = 0
            early_overtime_hours = 0.0
            initial_status = AttendanceStatus.CHECKED_IN
            check_note_parts = []
            if note and note.strip():
                check_note_parts.append(note.strip())

            if sched_in:
                try:
                    parts = sched_in.split(":")
                    sched_total_mins = int(parts[0]) * 60 + int(parts[1])
                    actual_total_mins = now_local.hour * 60 + now_local.minute
                    diff = actual_total_mins - sched_total_mins

                    if diff <= 0:
                        # Exactly on time or early
                        is_buffer_used = False
                        is_late = False
                        late_minutes = 0
                        if u_loaded.calculate_early_overtime:
                            sched_in_local = datetime(
                                now_local.year, now_local.month, now_local.day,
                                int(parts[0]), int(parts[1]), 0, tzinfo=now_local.tzinfo
                            )
                            sched_in_utc = sched_in_local.astimezone(timezone.utc)
                            if now_utc < sched_in_utc:
                                early_overtime_hours = round(
                                    (sched_in_utc - now_utc).total_seconds() / 3600.0, 2
                                )
                    elif 0 < diff <= buffer_mins:
                        # Within 10-minute grace buffer
                        current_month_prefix = today[:7]
                        buf_count_stmt = (
                            select(func.count(Attendance.id))
                            .where(
                                Attendance.user_id == user.id,
                                Attendance.date.startswith(current_month_prefix),
                                Attendance.date != today,
                                Attendance.is_buffer_used == True,
                            )
                        )
                        used_so_far = (await session.execute(buf_count_stmt)).scalar_one() or 0

                        if used_so_far < monthly_limit:
                            is_buffer_used = True
                            is_late = False
                            late_minutes = diff
                            check_note_parts.append(
                                f"Grace buffer used (Day {used_so_far + 1}/{monthly_limit} this month, +{diff}m)"
                            )
                        else:
                            # 3-day buffer limit reached! Mark as half day leave
                            is_buffer_used = False
                            is_late = True
                            late_minutes = diff
                            initial_status = AttendanceStatus.HALF_DAY
                            check_note_parts.append(
                                f"Late check-in (+{diff}m past {sched_in}) - Exceeded {monthly_limit}-day monthly buffer. Marked as Half Day Leave"
                            )
                    else:
                        # Past the 10-minute buffer window! Mark as half day leave
                        is_buffer_used = False
                        is_late = True
                        late_minutes = diff
                        initial_status = AttendanceStatus.HALF_DAY
                        check_note_parts.append(
                            f"Late check-in (+{diff}m past {sched_in}, buffer exceeded). Marked as Half Day Leave"
                        )
                except Exception as ex:
                    # In case of parse error, proceed safely
                    pass

            if requires_approval:
                gps_desc = f"GPS: ({latitude:.5f}, {longitude:.5f})" if latitude and longitude else "GPS unavailable"
                check_note_parts.append(f"Off-network check-in (IP: {ip_address or 'Unknown'}, {gps_desc}). Awaiting Admin Approval.")

            final_note = " | ".join(check_note_parts) if check_note_parts else None
            if final_note and len(final_note) > 250:
                final_note = final_note[:250]

            record = Attendance(
                user_id=user.id,
                date=today,
                check_in_time=now_utc,
                check_out_time=None,
                total_hours=0.0,
                status=initial_status,
                schedule_check_in=sched_in,
                schedule_check_out=sched_out,
                is_buffer_used=is_buffer_used,
                is_late=is_late,
                late_minutes=late_minutes,
                check_in_note=final_note,
                ip_address=ip_address,
                approval_status=approval_status,
                requires_approval=requires_approval,
                latitude=latitude,
                longitude=longitude,
                accuracy=accuracy,
                wifi_ssid=wifi_ssid,
                early_overtime_hours=early_overtime_hours,
            )
            session.add(record)

            # Keep login tracking fields updated for user
            user.last_login_at = now_utc
            if user.today_first_login_date != today:
                user.today_first_login_date = today
                user.today_first_login_at = now_utc

            await session.commit()
            await session.refresh(record)

        # If approval required, dispatch notifications to Super Admins, Admins, In-Charges and Team Leaders
        if record.requires_approval and record.approval_status == "PENDING":
            await AttendanceService._dispatch_off_network_approval_notifications(
                session=session,
                user=user,
                record=record,
                punch_type="CHECK_IN",
                ip_address=ip_address,
                latitude=latitude,
                longitude=longitude,
            )

        # High-visibility console log showing detected IP and verification
        gps_summary = (
            f"Lat {latitude:.5f}, Lng {longitude:.5f} (Acc: {accuracy or 0:.1f}m)"
            if latitude and longitude
            else "Not Provided / Unavailable"
        )
        verification_text = (
            "ON-NETWORK (APPROVED - No Approval Required)"
            if not record.requires_approval
            else "OFF-NETWORK (PENDING - Supervisor Approval Required)"
        )
        log_attendance_event(
            event_type="ATTENDANCE CHECK-IN",
            user=user,
            ip_address=ip_address,
            details={
                "Allowed Wi-Fi IPs": effective_allowed_ips or "None",
                "Allowed SSID": f"{effective_ssid or 'None'} (Client SSID: {wifi_ssid or 'None'})",
                "Network Match": f"{not record.requires_approval} -> {verification_text}",
                "GPS Location": gps_summary,
                "Shift / Buffer Status": f"Status: {record.status.value} | Late: {record.is_late} | Buffer Used: {record.is_buffer_used}",
                "Approval Status": record.approval_status,
                "Check-In Note": record.check_in_note or "None",
            },
        )

        # Broadcast real-time event
        await broadcaster.broadcast(
            "ATTENDANCE_UPDATED",
            {
                "action": "CHECK_IN",
                "user_id": str(user.id),
                "user_name": user.full_name,
                "date": record.date,
                "status": record.status.value,
                "check_in_time": record.check_in_time.isoformat(),
                "is_late": record.is_late,
                "is_buffer_used": record.is_buffer_used,
                "approval_status": record.approval_status,
                "requires_approval": record.requires_approval,
            },
        )
        return record

    @staticmethod
    async def process_missed_checkouts(
        session: AsyncSession,
        now_local: Optional[datetime] = None,
    ) -> dict:
        """
        1. Midnight auto-checkout: Any unclosed attendance from a previous date (date < today)
           is automatically checked out at its scheduled checkout time with 0 overtime.
        2. Missed-checkout overtime request: Any active attendance for today past its scheduled
           checkout time with overtime_status == 'NONE' generates a PENDING overtime request
           assigned to Admins and Super Admins.
        """
        local_now = now_local or datetime.now().astimezone()
        today_str = local_now.strftime("%Y-%m-%d")
        now_utc = local_now.astimezone(timezone.utc)

        auto_closed_count = 0
        overtime_requested_count = 0

        # 1. Midnight auto-checkout for previous days still open
        past_stmt = (
            select(Attendance)
            .options(selectinload(Attendance.user).selectinload(User.schedule))
            .where(
                Attendance.check_out_time.is_(None),
                Attendance.date < today_str,
            )
        )
        past_records = (await session.execute(past_stmt)).scalars().all()
        for att in past_records:
            sched_dt = AttendanceService._get_scheduled_checkout_dt(att, att.user, tzinfo=local_now.tzinfo)
            if not sched_dt:
                sched_dt = att.check_in_time
            AttendanceService._finalize_on_time_checkout(
                att,
                sched_dt,
                "[Auto Check-Out] Missed check-out before midnight; marked checked out on time with no overtime.",
            )
            if att.overtime_status in ("NONE", "PENDING"):
                att.overtime_status = "AUTO_CLOSED"
                att.overtime_rejection_reason = "Missed check-out before 12:00 AM midnight; no overtime granted."
            att.updated_at = now_utc
            auto_closed_count += 1

        # 2. Today's active attendances past scheduled checkout time
        today_stmt = (
            select(Attendance)
            .options(selectinload(Attendance.user).selectinload(User.schedule))
            .where(
                Attendance.date == today_str,
                Attendance.check_in_time.isnot(None),
                Attendance.check_out_time.is_(None),
                Attendance.overtime_status == "NONE",
            )
        )
        today_records = (await session.execute(today_stmt)).scalars().all()
        pending_to_notify = []
        for att in today_records:
            u = att.user
            if not u:
                continue
            sched_dt = AttendanceService._get_scheduled_checkout_dt(att, u, tzinfo=local_now.tzinfo)
            if sched_dt and now_utc >= sched_dt:
                att.overtime_status = "PENDING"
                att.overtime_requested_at = now_utc
                att.updated_at = now_utc
                sched_out_str = att.schedule_check_out or (
                    u.check_out_time or (u.schedule.check_out_time if u.schedule else "")
                ) or ""
                pending_to_notify.append((u, att, sched_out_str))
                overtime_requested_count += 1

        if auto_closed_count > 0 or overtime_requested_count > 0:
            await session.commit()

        for u, att, sched_out_str in pending_to_notify:
            await AttendanceService._dispatch_overtime_notifications(
                session=session,
                user=u,
                record=att,
                sched_out_str=sched_out_str,
            )

        return {
            "auto_closed": auto_closed_count,
            "overtime_requested": overtime_requested_count,
        }

    @staticmethod
    async def list_pending_overtime_approvals(
        session: AsyncSession,
        current_user: User,
        branch: Optional[str] = None,
    ) -> List[Attendance]:
        """List all attendance records with PENDING overtime / auto-checkout requests (Admin & Super Admin only)."""
        if current_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can view overtime approval requests.",
            )

        user_alias = aliased(User)
        stmt = (
            select(Attendance)
            .join(user_alias, Attendance.user_id == user_alias.id)
            .options(
                selectinload(Attendance.user).selectinload(User.schedule),
                selectinload(Attendance.approved_by),
            )
            .where(Attendance.overtime_status == "PENDING")
            .order_by(desc(Attendance.overtime_requested_at), desc(Attendance.check_in_time))
        )

        if current_user.role == Role.ADMIN and current_user.branch and current_user.branch.strip():
            admin_branch_clean = current_user.branch.strip().lower()
            stmt = stmt.where(func.lower(func.trim(user_alias.branch)) == admin_branch_clean)

        if branch and branch.strip() and branch.strip().upper() != "ALL":
            b_clean = branch.strip().lower()
            stmt = stmt.where(func.lower(func.trim(user_alias.branch)) == b_clean)

        res = await session.execute(stmt)
        return list(res.scalars().all())

    @staticmethod
    async def approve_overtime(
        session: AsyncSession,
        attendance_id: uuid.UUID,
        admin_user: User,
    ) -> Attendance:
        """Approve an overtime / missed-checkout request (Admin & Super Admin only)."""
        if admin_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can approve overtime requests.",
            )

        stmt = (
            select(Attendance)
            .options(
                selectinload(Attendance.user).selectinload(User.schedule),
                selectinload(Attendance.approved_by),
            )
            .where(Attendance.id == attendance_id)
        )
        record = (await session.execute(stmt)).scalar_one_or_none()
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Attendance record not found.",
            )

        if admin_user.role == Role.ADMIN and admin_user.branch and admin_user.branch.strip():
            target_branch = (record.user.branch or "").strip().lower() if record.user else ""
            if target_branch != admin_user.branch.strip().lower():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Admins can only approve overtime for users in their branch ('{admin_user.branch}').",
                )

        now_utc = datetime.now(timezone.utc)
        record.overtime_status = "APPROVED"
        record.overtime_approved_by_id = admin_user.id
        record.overtime_approved_at = now_utc
        record.overtime_rejection_reason = None

        sched_checkout_dt = AttendanceService._get_scheduled_checkout_dt(record, record.user)
        if record.check_out_time and sched_checkout_dt and record.check_out_time > sched_checkout_dt:
            record.overtime_hours = round(
                (record.check_out_time - sched_checkout_dt).total_seconds() / 3600.0, 2
            )

        record.updated_at = now_utc
        await session.commit()
        await session.refresh(record)

        try:
            from app.services.notification_service import NotificationService
            await NotificationService.create(
                session=session,
                user_id=record.user_id,
                title="Overtime Approved",
                message=f"Your overtime request for {record.date} has been approved by {admin_user.full_name}.",
                notification_type="OVERTIME_APPROVAL_DECIDED",
                link="/attendance",
            )
        except Exception as ex:
            logger.error(f"Failed to create overtime approval notification: {ex}")

        await broadcaster.broadcast(
            "ATTENDANCE_UPDATED",
            {
                "action": "OVERTIME_APPROVED",
                "attendance_id": str(record.id),
                "user_id": str(record.user_id),
                "date": record.date,
                "overtime_status": "APPROVED",
                "overtime_hours": record.overtime_hours,
            },
        )
        return record

    @staticmethod
    async def reject_overtime(
        session: AsyncSession,
        attendance_id: uuid.UUID,
        admin_user: User,
        reason: Optional[str] = None,
    ) -> Attendance:
        """Reject an overtime request; marks user as checked out on scheduled time with 0 overtime."""
        if admin_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can reject overtime requests.",
            )

        stmt = (
            select(Attendance)
            .options(
                selectinload(Attendance.user).selectinload(User.schedule),
                selectinload(Attendance.approved_by),
            )
            .where(Attendance.id == attendance_id)
        )
        record = (await session.execute(stmt)).scalar_one_or_none()
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Attendance record not found.",
            )

        if admin_user.role == Role.ADMIN and admin_user.branch and admin_user.branch.strip():
            target_branch = (record.user.branch or "").strip().lower() if record.user else ""
            if target_branch != admin_user.branch.strip().lower():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Admins can only reject overtime for users in their branch ('{admin_user.branch}').",
                )

        now_utc = datetime.now(timezone.utc)
        clean_reason = reason.strip() if reason and reason.strip() else "Overtime not approved"
        record.overtime_status = "REJECTED"
        record.overtime_approved_by_id = admin_user.id
        record.overtime_approved_at = now_utc
        record.overtime_rejection_reason = clean_reason

        sched_checkout_dt = AttendanceService._get_scheduled_checkout_dt(record, record.user)
        if not sched_checkout_dt:
            sched_checkout_dt = record.check_out_time or record.check_in_time
        AttendanceService._finalize_on_time_checkout(
            record,
            sched_checkout_dt,
            f"[Auto Check-Out] Overtime rejected ({clean_reason}); marked checked out on scheduled time.",
        )

        record.updated_at = now_utc
        await session.commit()
        await session.refresh(record)

        try:
            from app.services.notification_service import NotificationService
            await NotificationService.create(
                session=session,
                user_id=record.user_id,
                title="Overtime Rejected",
                message=f"Your overtime request for {record.date} was rejected by {admin_user.full_name}. Marked checked out on time with no overtime.",
                notification_type="OVERTIME_APPROVAL_DECIDED",
                link="/attendance",
            )
        except Exception as ex:
            logger.error(f"Failed to create overtime rejection notification: {ex}")

        await broadcaster.broadcast(
            "ATTENDANCE_UPDATED",
            {
                "action": "OVERTIME_REJECTED",
                "attendance_id": str(record.id),
                "user_id": str(record.user_id),
                "date": record.date,
                "overtime_status": "REJECTED",
                "overtime_hours": 0.0,
            },
        )
        return record

    @staticmethod
    def _get_scheduled_checkout_dt(
        record: Attendance,
        user: Optional[User] = None,
        tzinfo: Optional[Any] = None,
    ) -> Optional[datetime]:
        """Resolve the scheduled checkout datetime (UTC) for an attendance record's date."""
        u = user or record.user
        sched_out = record.schedule_check_out or (
            (u.check_out_time or (u.schedule.check_out_time if getattr(u, "schedule", None) else None))
            if u
            else None
        )
        if not sched_out or ":" not in sched_out:
            return None
        try:
            parts = sched_out.strip().split(":")
            hour, minute = int(parts[0]), int(parts[1])
            d = datetime.strptime(record.date.strip(), "%Y-%m-%d").date()
            tz = tzinfo or datetime.now().astimezone().tzinfo
            local_dt = datetime(d.year, d.month, d.day, hour, minute, 0, tzinfo=tz)
            return local_dt.astimezone(timezone.utc)
        except Exception:
            return None

    @staticmethod
    def _finalize_on_time_checkout(
        record: Attendance,
        sched_checkout_dt: datetime,
        note_msg: str,
    ) -> None:
        """Mark attendance record as checked out at scheduled checkout time with zero overtime."""
        checkout_dt = max(sched_checkout_dt, record.check_in_time)
        record.check_out_time = checkout_dt
        duration_seconds = max(0.0, (checkout_dt - record.check_in_time).total_seconds())
        total_hours = round(duration_seconds / 3600.0, 2)
        record.total_hours = total_hours
        record.overtime_hours = 0.0

        if record.status == AttendanceStatus.HALF_DAY or record.is_late:
            record.status = AttendanceStatus.HALF_DAY
        elif total_hours < 4.0:
            record.status = AttendanceStatus.HALF_DAY
        else:
            record.status = AttendanceStatus.PRESENT

        combined_out = (
            f"{record.check_out_note} | {note_msg}"
            if record.check_out_note
            else note_msg
        )
        record.check_out_note = combined_out[-250:] if len(combined_out) > 250 else combined_out

    @staticmethod
    async def _dispatch_overtime_notifications(
        session: AsyncSession,
        user: User,
        record: Attendance,
        sched_out_str: str,
    ) -> None:
        """Notify Admins (in user's branch) and Super Admins when a user misses scheduled checkout."""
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
            notif_title = "Overtime / Auto Check-out Request"
            notif_msg = (
                f"{user.full_name} ({user.branch or 'General'}) did not check out at scheduled time "
                f"({sched_out_str}) on {record.date}. Approve overtime or reject to close on time."
            )
            for adm in admins:
                try:
                    await NotificationService.create(
                        session=session,
                        user_id=adm.id,
                        title=notif_title,
                        message=notif_msg,
                        notification_type="OVERTIME_APPROVAL_REQUEST",
                        link="/approvals?tab=overtime",
                    )
                except Exception as ex:
                    logger.error(f"Failed to deliver overtime notification to admin {adm.id}: {ex}")

            await broadcaster.broadcast(
                "OVERTIME_APPROVAL_REQUESTED",
                {
                    "attendance_id": str(record.id),
                    "user_id": str(user.id),
                    "user_name": user.full_name,
                    "date": record.date,
                    "branch": user.branch,
                    "schedule_check_out": sched_out_str,
                },
            )
        except Exception as ex:
            logger.error(f"Failed to dispatch overtime notifications: {ex}")

    @staticmethod
    async def check_out(
        session: AsyncSession,
        user: User,
        note: Optional[str] = None,
        ip_address: Optional[str] = None,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
        accuracy: Optional[float] = None,
        wifi_ssid: Optional[str] = None,
    ) -> Attendance:
        today = AttendanceService.get_today_date_str()
        now_utc = datetime.now(timezone.utc)

        stmt = (
            select(Attendance)
            .options(
                selectinload(Attendance.user).selectinload(User.schedule),
                selectinload(Attendance.approved_by),
            )
            .where(Attendance.user_id == user.id, Attendance.date == today)
        )
        record = (await session.execute(stmt)).scalar_one_or_none()

        if not record or record.check_out_time is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No active check-in session found for today. Please check in first.",
            )

        checkout_requires_approval, effective_allowed_ips, effective_ssid = (
            await AttendanceService._evaluate_network_restriction(
                session, user, ip_address=ip_address, wifi_ssid=wifi_ssid
            )
        )

        record.check_out_time = now_utc
        duration_seconds = max(0.0, (now_utc - record.check_in_time).total_seconds())
        total_hours = round(duration_seconds / 3600.0, 2)
        record.total_hours = total_hours

        # If it was already marked HALF_DAY due to late check-in, preserve HALF_DAY!
        if record.status == AttendanceStatus.HALF_DAY or record.is_late:
            record.status = AttendanceStatus.HALF_DAY
        else:
            # Mark half-day if less than 4 hours worked, otherwise present
            if total_hours < 4.0:
                record.status = AttendanceStatus.HALF_DAY
            else:
                record.status = AttendanceStatus.PRESENT

        record.checkout_requires_approval = checkout_requires_approval
        record.check_out_ip_address = ip_address
        record.check_out_latitude = latitude
        record.check_out_longitude = longitude
        record.check_out_accuracy = accuracy
        record.check_out_wifi_ssid = wifi_ssid

        if checkout_requires_approval:
            record.requires_approval = True
            record.approval_status = "PENDING"
            record.approved_by_id = None
            record.approved_at = None
            record.rejection_reason = None

        # Evaluate overtime beyond scheduled checkout time
        sched_checkout_dt = AttendanceService._get_scheduled_checkout_dt(record, user)
        dispatch_overtime_notif = False
        if sched_checkout_dt and now_utc > sched_checkout_dt:
            if record.overtime_status == "APPROVED":
                record.overtime_hours = round((now_utc - sched_checkout_dt).total_seconds() / 3600.0, 2)
            elif record.overtime_status == "REJECTED":
                AttendanceService._finalize_on_time_checkout(
                    record,
                    sched_checkout_dt,
                    "[Auto Check-Out] Overtime was rejected; marked checked out on scheduled time.",
                )
            elif record.overtime_status == "NONE":
                record.overtime_status = "PENDING"
                record.overtime_requested_at = now_utc
                record.overtime_hours = 0.0
                dispatch_overtime_notif = True
            else:
                record.overtime_hours = 0.0
        else:
            record.overtime_hours = 0.0

        final_out_note = note.strip() if note and note.strip() else None
        if checkout_requires_approval:
            gps_desc = f"GPS: ({latitude:.5f}, {longitude:.5f})" if latitude and longitude else "GPS unavailable"
            off_net_msg = f"Off-network check-out (IP: {ip_address or 'Unknown'}, {gps_desc}). Awaiting Admin Approval."
            final_out_note = f"{final_out_note} | {off_net_msg}" if final_out_note else off_net_msg

        if final_out_note:
            combined_out = (
                f"{record.check_out_note} | {final_out_note}"
                if record.check_out_note
                else final_out_note
            )
            record.check_out_note = combined_out[-250:] if len(combined_out) > 250 else combined_out
        record.updated_at = now_utc

        await session.commit()
        await session.refresh(record)

        if dispatch_overtime_notif:
            sched_out_str = record.schedule_check_out or (
                user.check_out_time or (user.schedule.check_out_time if getattr(user, "schedule", None) else "")
            ) or "scheduled time"
            await AttendanceService._dispatch_overtime_notifications(
                session=session,
                user=user,
                record=record,
                sched_out_str=sched_out_str,
            )

        if checkout_requires_approval:
            await AttendanceService._dispatch_off_network_approval_notifications(
                session=session,
                user=user,
                record=record,
                punch_type="CHECK_OUT",
                ip_address=ip_address,
                latitude=latitude,
                longitude=longitude,
            )

        gps_summary = (
            f"Lat {latitude:.5f}, Lng {longitude:.5f} (Acc: {accuracy or 0:.1f}m)"
            if latitude and longitude
            else "Not Provided / Unavailable"
        )
        verification_text = (
            "ON-NETWORK (APPROVED - No Approval Required)"
            if not checkout_requires_approval
            else "OFF-NETWORK (PENDING - Supervisor Approval Required)"
        )

        # High-visibility console log showing detected IP and check-out
        log_attendance_event(
            event_type="ATTENDANCE CHECK-OUT",
            user=user,
            ip_address=ip_address,
            details={
                "Allowed Wi-Fi IPs": effective_allowed_ips or "None",
                "Allowed SSID": f"{effective_ssid or 'None'} (Client SSID: {wifi_ssid or 'None'})",
                "Network Match": f"{not checkout_requires_approval} -> {verification_text}",
                "GPS Location": gps_summary,
                "Worked Hours": f"{record.total_hours:.2f} hrs",
                "Final Shift Status": record.status.value,
                "Approval Status": record.approval_status,
                "Check-In Time": record.check_in_time.strftime("%Y-%m-%d %H:%M:%S UTC") if record.check_in_time else "None",
                "Check-Out Time": record.check_out_time.strftime("%Y-%m-%d %H:%M:%S UTC") if record.check_out_time else "None",
                "Check-In Note": record.check_in_note or "None",
                "Check-Out Note": record.check_out_note or "None",
            },
        )

        out_dt = record.check_out_time or now_utc
        # Broadcast real-time event
        await broadcaster.broadcast(
            "ATTENDANCE_UPDATED",
            {
                "action": "CHECK_OUT",
                "user_id": str(user.id),
                "user_name": user.full_name,
                "date": record.date,
                "check_out_time": out_dt.isoformat(),
                "total_hours": record.total_hours,
                "status": record.status.value,
                "approval_status": record.approval_status,
                "requires_approval": record.requires_approval,
                "checkout_requires_approval": record.checkout_requires_approval,
            },
        )
        return record

    @staticmethod
    async def process_missed_checkouts(
        session: AsyncSession,
        now_local: Optional[datetime] = None,
    ) -> dict:
        """
        1. Midnight auto-checkout: Any unclosed attendance from a previous date (date < today)
           is automatically checked out at its scheduled checkout time with 0 overtime.
        2. Missed-checkout overtime request: Any active attendance for today past its scheduled
           checkout time with overtime_status == 'NONE' generates a PENDING overtime request
           assigned to Admins and Super Admins.
        """
        local_now = now_local or datetime.now().astimezone()
        today_str = local_now.strftime("%Y-%m-%d")
        now_utc = local_now.astimezone(timezone.utc)

        auto_closed_count = 0
        overtime_requested_count = 0

        # 1. Midnight auto-checkout for previous days still open
        past_stmt = (
            select(Attendance)
            .options(selectinload(Attendance.user).selectinload(User.schedule))
            .where(
                Attendance.check_out_time.is_(None),
                Attendance.date < today_str,
            )
        )
        past_records = (await session.execute(past_stmt)).scalars().all()
        for att in past_records:
            sched_dt = AttendanceService._get_scheduled_checkout_dt(att, att.user, tzinfo=local_now.tzinfo)
            if not sched_dt:
                sched_dt = att.check_in_time
            AttendanceService._finalize_on_time_checkout(
                att,
                sched_dt,
                "[Auto Check-Out] Missed check-out before midnight; marked checked out on time with no overtime.",
            )
            if att.overtime_status in ("NONE", "PENDING"):
                att.overtime_status = "AUTO_CLOSED"
                att.overtime_rejection_reason = "Missed check-out before 12:00 AM midnight; no overtime granted."
            att.updated_at = now_utc
            auto_closed_count += 1

        # 2. Today's active attendances past scheduled checkout time
        today_stmt = (
            select(Attendance)
            .options(selectinload(Attendance.user).selectinload(User.schedule))
            .where(
                Attendance.date == today_str,
                Attendance.check_in_time.isnot(None),
                Attendance.check_out_time.is_(None),
                Attendance.overtime_status == "NONE",
            )
        )
        today_records = (await session.execute(today_stmt)).scalars().all()
        pending_to_notify = []
        for att in today_records:
            u = att.user
            if not u:
                continue
            sched_dt = AttendanceService._get_scheduled_checkout_dt(att, u, tzinfo=local_now.tzinfo)
            if sched_dt and now_utc >= sched_dt:
                att.overtime_status = "PENDING"
                att.overtime_requested_at = now_utc
                att.updated_at = now_utc
                sched_out_str = att.schedule_check_out or (
                    u.check_out_time or (u.schedule.check_out_time if u.schedule else "")
                ) or ""
                pending_to_notify.append((u, att, sched_out_str))
                overtime_requested_count += 1

        if auto_closed_count > 0 or overtime_requested_count > 0:
            await session.commit()

        for u, att, sched_out_str in pending_to_notify:
            await AttendanceService._dispatch_overtime_notifications(
                session=session,
                user=u,
                record=att,
                sched_out_str=sched_out_str,
            )

        return {
            "auto_closed": auto_closed_count,
            "overtime_requested": overtime_requested_count,
        }

    @staticmethod
    async def list_pending_overtime_approvals(
        session: AsyncSession,
        current_user: User,
        branch: Optional[str] = None,
    ) -> List[Attendance]:
        """List all attendance records with PENDING overtime / auto-checkout requests (Admin & Super Admin only)."""
        if current_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can view overtime approval requests.",
            )

        user_alias = aliased(User)
        stmt = (
            select(Attendance)
            .join(user_alias, Attendance.user_id == user_alias.id)
            .options(
                selectinload(Attendance.user).selectinload(User.schedule),
                selectinload(Attendance.approved_by),
            )
            .where(Attendance.overtime_status == "PENDING")
            .order_by(desc(Attendance.overtime_requested_at), desc(Attendance.check_in_time))
        )

        if current_user.role == Role.ADMIN and current_user.branch and current_user.branch.strip():
            admin_branch_clean = current_user.branch.strip().lower()
            stmt = stmt.where(func.lower(func.trim(user_alias.branch)) == admin_branch_clean)

        if branch and branch.strip() and branch.strip().upper() != "ALL":
            b_clean = branch.strip().lower()
            stmt = stmt.where(func.lower(func.trim(user_alias.branch)) == b_clean)

        res = await session.execute(stmt)
        return list(res.scalars().all())

    @staticmethod
    async def approve_overtime(
        session: AsyncSession,
        attendance_id: uuid.UUID,
        admin_user: User,
    ) -> Attendance:
        """Approve an overtime / missed-checkout request (Admin & Super Admin only)."""
        if admin_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can approve overtime requests.",
            )

        stmt = (
            select(Attendance)
            .options(
                selectinload(Attendance.user).selectinload(User.schedule),
                selectinload(Attendance.approved_by),
            )
            .where(Attendance.id == attendance_id)
        )
        record = (await session.execute(stmt)).scalar_one_or_none()
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Attendance record not found.",
            )

        if admin_user.role == Role.ADMIN and admin_user.branch and admin_user.branch.strip():
            target_branch = (record.user.branch or "").strip().lower() if record.user else ""
            if target_branch != admin_user.branch.strip().lower():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Admins can only approve overtime for users in their branch ('{admin_user.branch}').",
                )

        now_utc = datetime.now(timezone.utc)
        record.overtime_status = "APPROVED"
        record.overtime_approved_by_id = admin_user.id
        record.overtime_approved_at = now_utc
        record.overtime_rejection_reason = None

        sched_checkout_dt = AttendanceService._get_scheduled_checkout_dt(record, record.user)
        if record.check_out_time and sched_checkout_dt and record.check_out_time > sched_checkout_dt:
            record.overtime_hours = round(
                (record.check_out_time - sched_checkout_dt).total_seconds() / 3600.0, 2
            )

        record.updated_at = now_utc
        await session.commit()
        await session.refresh(record)

        try:
            from app.services.notification_service import NotificationService
            await NotificationService.create(
                session=session,
                user_id=record.user_id,
                title="Overtime Approved",
                message=f"Your overtime request for {record.date} has been approved by {admin_user.full_name}.",
                notification_type="OVERTIME_APPROVAL_DECIDED",
                link="/attendance",
            )
        except Exception as ex:
            logger.error(f"Failed to create overtime approval notification: {ex}")

        await broadcaster.broadcast(
            "ATTENDANCE_UPDATED",
            {
                "action": "OVERTIME_APPROVED",
                "attendance_id": str(record.id),
                "user_id": str(record.user_id),
                "date": record.date,
                "overtime_status": "APPROVED",
                "overtime_hours": record.overtime_hours,
            },
        )
        return record

    @staticmethod
    async def reject_overtime(
        session: AsyncSession,
        attendance_id: uuid.UUID,
        admin_user: User,
        reason: Optional[str] = None,
    ) -> Attendance:
        """Reject an overtime request; marks user as checked out on scheduled time with 0 overtime."""
        if admin_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can reject overtime requests.",
            )

        stmt = (
            select(Attendance)
            .options(
                selectinload(Attendance.user).selectinload(User.schedule),
                selectinload(Attendance.approved_by),
            )
            .where(Attendance.id == attendance_id)
        )
        record = (await session.execute(stmt)).scalar_one_or_none()
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Attendance record not found.",
            )

        if admin_user.role == Role.ADMIN and admin_user.branch and admin_user.branch.strip():
            target_branch = (record.user.branch or "").strip().lower() if record.user else ""
            if target_branch != admin_user.branch.strip().lower():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Admins can only reject overtime for users in their branch ('{admin_user.branch}').",
                )

        now_utc = datetime.now(timezone.utc)
        clean_reason = reason.strip() if reason and reason.strip() else "Overtime not approved"
        record.overtime_status = "REJECTED"
        record.overtime_approved_by_id = admin_user.id
        record.overtime_approved_at = now_utc
        record.overtime_rejection_reason = clean_reason

        sched_checkout_dt = AttendanceService._get_scheduled_checkout_dt(record, record.user)
        if not sched_checkout_dt:
            sched_checkout_dt = record.check_out_time or record.check_in_time
        AttendanceService._finalize_on_time_checkout(
            record,
            sched_checkout_dt,
            f"[Auto Check-Out] Overtime rejected ({clean_reason}); marked checked out on scheduled time.",
        )

        record.updated_at = now_utc
        await session.commit()
        await session.refresh(record)

        try:
            from app.services.notification_service import NotificationService
            await NotificationService.create(
                session=session,
                user_id=record.user_id,
                title="Overtime Rejected",
                message=f"Your overtime request for {record.date} was rejected by {admin_user.full_name}. Marked checked out on time with no overtime.",
                notification_type="OVERTIME_APPROVAL_DECIDED",
                link="/attendance",
            )
        except Exception as ex:
            logger.error(f"Failed to create overtime rejection notification: {ex}")

        await broadcaster.broadcast(
            "ATTENDANCE_UPDATED",
            {
                "action": "OVERTIME_REJECTED",
                "attendance_id": str(record.id),
                "user_id": str(record.user_id),
                "date": record.date,
                "overtime_status": "REJECTED",
                "overtime_hours": 0.0,
            },
        )
        return record

    @staticmethod
    def _apply_role_filters(query, current_user: User):
        """Scope query according to organizational hierarchy roles"""
        if current_user.role == Role.SUPER_ADMIN:
            return query
        elif current_user.role == Role.ADMIN:
            if current_user.branch:
                return query.where(
                    or_(
                        User.branch == current_user.branch,
                        User.id == current_user.id,
                    )
                )
            return query
        elif current_user.role == Role.IN_CHARGE:
            tl_ids_stmt = select(User.id).where(User.reports_to_id == current_user.id)
            return query.where(
                or_(
                    User.id == current_user.id,
                    and_(
                        User.branch == current_user.branch,
                        User.department == current_user.department,
                    ),
                    User.reports_to_id == current_user.id,
                    User.reports_to_id.in_(tl_ids_stmt),
                )
            )
        elif current_user.role == Role.TEAM_LEADER:
            return query.where(
                or_(
                    User.id == current_user.id,
                    User.reports_to_id == current_user.id,
                )
            )
        else:  # STAFF
            return query.where(Attendance.user_id == current_user.id)

    @staticmethod
    async def list_attendance_report(
        session: AsyncSession,
        current_user: User,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        branch_id: Optional[uuid.UUID] = None,
        department: Optional[str] = None,
        user_id: Optional[uuid.UUID] = None,
        status_filter: Optional[str] = None,
        skip: int = 0,
        limit: int = 50,
    ) -> AttendanceReportResponse:
        base_query = (
            select(Attendance)
            .join(User, Attendance.user_id == User.id)
            .options(selectinload(Attendance.user))
        )
        base_query = AttendanceService._apply_role_filters(base_query, current_user)

        # Filters
        if start_date:
            base_query = base_query.where(Attendance.date >= start_date)
        if end_date:
            base_query = base_query.where(Attendance.date <= end_date)
        if user_id:
            base_query = base_query.where(Attendance.user_id == user_id)
        if status_filter:
            base_query = base_query.where(Attendance.status == status_filter)
        if department:
            base_query = base_query.where(User.department.ilike(f"%{department.strip()}%"))
        if branch_id:
            b_stmt = select(Branch.name).where(Branch.id == branch_id)
            b_name = (await session.execute(b_stmt)).scalar_one_or_none()
            if b_name:
                base_query = base_query.where(User.branch.ilike(b_name.strip()))

        # Calculate KPI summary from full matching dataset
        subq = base_query.subquery()
        summary_stmt = select(
            func.count(subq.c.id).label("total_records"),
            func.coalesce(func.sum(subq.c.total_hours), 0.0).label("total_hours"),
            func.count(subq.c.id).filter(subq.c.check_out_time.is_(None)).label("currently_checked_in"),
            func.count(subq.c.id).filter(subq.c.status == AttendanceStatus.PRESENT).label("present_count"),
            func.count(subq.c.id).filter(subq.c.status == AttendanceStatus.HALF_DAY).label("half_day_count"),
        ).select_from(subq)

        sum_res = (await session.execute(summary_stmt)).one()
        tot_records = sum_res.total_records or 0
        tot_hours = round(float(sum_res.total_hours or 0.0), 2)
        avg_hours = round(tot_hours / tot_records, 2) if tot_records > 0 else 0.0

        summary = AttendanceReportSummary(
            total_records=tot_records,
            total_hours=tot_hours,
            average_hours_per_day=avg_hours,
            currently_checked_in=sum_res.currently_checked_in or 0,
            present_count=sum_res.present_count or 0,
            half_day_count=sum_res.half_day_count or 0,
        )

        # Order & Paginate
        paginated_stmt = (
            base_query.order_by(desc(Attendance.date), desc(Attendance.check_in_time))
            .offset(skip)
            .limit(limit)
        )
        records = (await session.execute(paginated_stmt)).scalars().all()

        return AttendanceReportResponse(
            items=[AttendanceOut.model_validate(r) for r in records],
            total=tot_records,
            skip=skip,
            limit=limit,
            summary=summary,
        )

    @staticmethod
    async def export_excel_report(
        session: AsyncSession,
        current_user: User,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        branch_id: Optional[uuid.UUID] = None,
        department: Optional[str] = None,
        user_id: Optional[uuid.UUID] = None,
        status_filter: Optional[str] = None,
    ) -> bytes:
        base_query = (
            select(Attendance)
            .join(User, Attendance.user_id == User.id)
            .options(selectinload(Attendance.user))
        )
        base_query = AttendanceService._apply_role_filters(base_query, current_user)

        if start_date:
            base_query = base_query.where(Attendance.date >= start_date)
        if end_date:
            base_query = base_query.where(Attendance.date <= end_date)
        if user_id:
            base_query = base_query.where(Attendance.user_id == user_id)
        if status_filter:
            base_query = base_query.where(Attendance.status == status_filter)
        if department:
            base_query = base_query.where(User.department.ilike(f"%{department.strip()}%"))
        if branch_id:
            b_stmt = select(Branch.name).where(Branch.id == branch_id)
            b_name = (await session.execute(b_stmt)).scalar_one_or_none()
            if b_name:
                base_query = base_query.where(User.branch.ilike(b_name.strip()))

        stmt = base_query.order_by(desc(Attendance.date), desc(Attendance.check_in_time)).limit(5000)
        records = (await session.execute(stmt)).scalars().all()

        wb = Workbook()
        ws: Worksheet = cast(Worksheet, wb.active) if wb.active is not None else wb.create_sheet("Attendance Report")
        ws.title = "Attendance Report"

        headers = [
            "Date",
            "Employee Name",
            "Email",
            "Role",
            "Branch",
            "Department",
            "Scheduled Shift",
            "Check-In Time",
            "Check-Out Time",
            "Grace Buffer Used",
            "Hours Worked",
            "Status",
            "Notes",
        ]
        ws.append(headers)

        header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="4F46E5", end_color="4F46E5", fill_type="solid")
        center_align = Alignment(horizontal="center", vertical="center")
        left_align = Alignment(horizontal="left", vertical="center")
        thin_border = Border(
            left=Side(style="thin", color="E2E8F0"),
            right=Side(style="thin", color="E2E8F0"),
            top=Side(style="thin", color="E2E8F0"),
            bottom=Side(style="thin", color="E2E8F0"),
        )

        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = center_align

        total_hours_sum = 0.0

        for r_idx, att in enumerate(records, start=2):
            u = att.user
            in_str = att.check_in_time.astimezone().strftime("%I:%M %p") if att.check_in_time else "—"
            out_str = att.check_out_time.astimezone().strftime("%I:%M %p") if att.check_out_time else "Currently Active"
            sched_shift = (
                f"{att.schedule_check_in} - {att.schedule_check_out}"
                if att.schedule_check_in and att.schedule_check_out
                else (att.schedule_check_in or "—")
            )
            buffer_used_str = (
                "Yes (Grace Allowed)"
                if att.is_buffer_used
                else ("Late Check-in" if att.is_late else "No (On Time)")
            )
            notes = " | ".join(filter(None, [att.check_in_note, att.check_out_note])) or "—"
            total_hours_sum += att.total_hours

            row_data = [
                att.date,
                u.full_name if u else "—",
                u.email if u else "—",
                u.role.value if u and u.role else "—",
                u.branch if u and u.branch else "—",
                u.department if u and u.department else "—",
                sched_shift,
                in_str,
                out_str,
                buffer_used_str,
                att.total_hours,
                att.status.value,
                notes,
            ]
            ws.append(row_data)

            for c_idx in range(1, len(row_data) + 1):
                cell = ws.cell(row=r_idx, column=c_idx)
                cell.border = thin_border
                cell.alignment = left_align

        # Auto-adjust column widths
        for col in ws.columns:
            max_len = max(len(str(cell.value or "")) for cell in col)
            first_cell = col[0]
            col_letter = get_column_letter(first_cell.column) if hasattr(first_cell, "column") and isinstance(first_cell.column, int) else "A"
            ws.column_dimensions[col_letter].width = max(max_len + 3, 12)

        out_io = io.BytesIO()
        wb.save(out_io)
        out_io.seek(0)
        return out_io.getvalue()

    @staticmethod
    async def list_pending_checkin_approvals(
        session: AsyncSession,
        current_user: User,
        branch: Optional[str] = None,
    ) -> List[Attendance]:
        """
        List attendance records requiring supervisor review (off-network check-ins).
        Super Admin sees all, Admin sees records for employees in their branch,
        In-Charge sees records for their branch/department, Team Leader sees records for their department/subordinates.
        Level 5 Staff users cannot review check-ins.
        """
        if current_user.role == Role.STAFF:
            return []

        user_alias = aliased(User)
        stmt = (
            select(Attendance)
            .join(user_alias, Attendance.user_id == user_alias.id)
            .options(selectinload(Attendance.user), selectinload(Attendance.approved_by))
            .where(
                Attendance.requires_approval == True,
                Attendance.approval_status == "PENDING",
            )
            .order_by(desc(Attendance.check_in_time))
        )

        if current_user.role != Role.SUPER_ADMIN:
            if current_user.role == Role.ADMIN:
                if current_user.branch and current_user.branch.strip():
                    admin_branch_clean = current_user.branch.strip().lower()
                    stmt = stmt.where(
                        or_(
                            func.lower(func.trim(user_alias.branch)) == admin_branch_clean,
                            user_alias.branch.is_(None),
                        )
                    )
            elif current_user.role == Role.IN_CHARGE:
                tl_ids_stmt = select(User.id).where(User.reports_to_id == current_user.id)
                conds = []
                if current_user.branch and current_user.branch.strip():
                    conds.append(func.lower(func.trim(user_alias.branch)) == current_user.branch.strip().lower())
                if current_user.department and current_user.department.strip():
                    conds.append(func.lower(func.trim(user_alias.department)) == current_user.department.strip().lower())
                conds.append(user_alias.reports_to_id == current_user.id)
                conds.append(user_alias.reports_to_id.in_(tl_ids_stmt))
                if conds:
                    stmt = stmt.where(or_(*conds))
            elif current_user.role == Role.TEAM_LEADER:
                conds = [user_alias.reports_to_id == current_user.id]
                if current_user.department and current_user.department.strip():
                    conds.append(func.lower(func.trim(user_alias.department)) == current_user.department.strip().lower())
                stmt = stmt.where(or_(*conds))

        # Explicit branch filter if provided
        if branch and branch.strip() and branch.strip().upper() != "ALL":
            b_clean = branch.strip().lower()
            stmt = stmt.where(func.lower(func.trim(user_alias.branch)) == b_clean)

        res = await session.execute(stmt)
        return list(res.scalars().all())

    @staticmethod
    async def approve_check_in(
        session: AsyncSession,
        attendance_id: uuid.UUID,
        admin_user: User,
    ) -> Attendance:
        """Approve an off-network check-in request"""
        if admin_user.role == Role.STAFF:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Staff users cannot approve check-in requests.",
            )

        stmt = (
            select(Attendance)
            .options(selectinload(Attendance.user), selectinload(Attendance.approved_by))
            .where(Attendance.id == attendance_id)
        )
        record = (await session.execute(stmt)).scalar_one_or_none()
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Attendance record not found.",
            )

        was_checkout = bool(record.checkout_requires_approval and record.check_out_time)
        now_utc = datetime.now(timezone.utc)
        record.approval_status = "APPROVED"
        record.requires_approval = False
        record.checkout_requires_approval = False
        record.approved_by_id = admin_user.id
        record.approved_at = now_utc
        record.updated_at = now_utc

        await session.commit()
        await session.refresh(record)

        # Notify the user
        try:
            from app.services.notification_service import NotificationService
            punch_label = "check-out" if was_checkout else "check-in"
            await NotificationService.create(
                session=session,
                user_id=record.user_id,
                title="Check-out Approved" if was_checkout else "Check-in Approved",
                message=f"Your off-network {punch_label} for {record.date} has been approved by {admin_user.full_name}.",
                notification_type="CHECKIN_APPROVAL_DECIDED",
                link="/attendance",
            )
        except Exception as ex:
            logger.error(f"Failed to create check-in approval notification: {ex}")

        await broadcaster.broadcast(
            "ATTENDANCE_UPDATED",
            {
                "action": "CHECKIN_APPROVED",
                "attendance_id": str(record.id),
                "user_id": str(record.user_id),
                "date": record.date,
                "approval_status": "APPROVED",
                "approved_by": admin_user.full_name,
            },
        )
        return record

    @staticmethod
    async def process_missed_checkouts(
        session: AsyncSession,
        now_local: Optional[datetime] = None,
    ) -> dict:
        """
        1. Midnight auto-checkout: Any unclosed attendance from a previous date (date < today)
           is automatically checked out at its scheduled checkout time with 0 overtime.
        2. Missed-checkout overtime request: Any active attendance for today past its scheduled
           checkout time with overtime_status == 'NONE' generates a PENDING overtime request
           assigned to Admins and Super Admins.
        """
        local_now = now_local or datetime.now().astimezone()
        today_str = local_now.strftime("%Y-%m-%d")
        now_utc = local_now.astimezone(timezone.utc)

        auto_closed_count = 0
        overtime_requested_count = 0

        # 1. Midnight auto-checkout for previous days still open
        past_stmt = (
            select(Attendance)
            .options(selectinload(Attendance.user).selectinload(User.schedule))
            .where(
                Attendance.check_out_time.is_(None),
                Attendance.date < today_str,
            )
        )
        past_records = (await session.execute(past_stmt)).scalars().all()
        for att in past_records:
            sched_dt = AttendanceService._get_scheduled_checkout_dt(att, att.user, tzinfo=local_now.tzinfo)
            if not sched_dt:
                sched_dt = att.check_in_time
            AttendanceService._finalize_on_time_checkout(
                att,
                sched_dt,
                "[Auto Check-Out] Missed check-out before midnight; marked checked out on time with no overtime.",
            )
            if att.overtime_status in ("NONE", "PENDING"):
                att.overtime_status = "AUTO_CLOSED"
                att.overtime_rejection_reason = "Missed check-out before 12:00 AM midnight; no overtime granted."
            att.updated_at = now_utc
            auto_closed_count += 1

        # 2. Today's active attendances past scheduled checkout time
        today_stmt = (
            select(Attendance)
            .options(selectinload(Attendance.user).selectinload(User.schedule))
            .where(
                Attendance.date == today_str,
                Attendance.check_in_time.isnot(None),
                Attendance.check_out_time.is_(None),
                Attendance.overtime_status == "NONE",
            )
        )
        today_records = (await session.execute(today_stmt)).scalars().all()
        pending_to_notify = []
        for att in today_records:
            u = att.user
            if not u:
                continue
            sched_dt = AttendanceService._get_scheduled_checkout_dt(att, u, tzinfo=local_now.tzinfo)
            if sched_dt and now_utc >= sched_dt:
                att.overtime_status = "PENDING"
                att.overtime_requested_at = now_utc
                att.updated_at = now_utc
                sched_out_str = att.schedule_check_out or (
                    u.check_out_time or (u.schedule.check_out_time if u.schedule else "")
                ) or ""
                pending_to_notify.append((u, att, sched_out_str))
                overtime_requested_count += 1

        if auto_closed_count > 0 or overtime_requested_count > 0:
            await session.commit()

        for u, att, sched_out_str in pending_to_notify:
            await AttendanceService._dispatch_overtime_notifications(
                session=session,
                user=u,
                record=att,
                sched_out_str=sched_out_str,
            )

        return {
            "auto_closed": auto_closed_count,
            "overtime_requested": overtime_requested_count,
        }

    @staticmethod
    async def list_pending_overtime_approvals(
        session: AsyncSession,
        current_user: User,
        branch: Optional[str] = None,
    ) -> List[Attendance]:
        """List all attendance records with PENDING overtime / auto-checkout requests (Admin & Super Admin only)."""
        if current_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can view overtime approval requests.",
            )

        user_alias = aliased(User)
        stmt = (
            select(Attendance)
            .join(user_alias, Attendance.user_id == user_alias.id)
            .options(
                selectinload(Attendance.user).selectinload(User.schedule),
                selectinload(Attendance.approved_by),
            )
            .where(Attendance.overtime_status == "PENDING")
            .order_by(desc(Attendance.overtime_requested_at), desc(Attendance.check_in_time))
        )

        if current_user.role == Role.ADMIN and current_user.branch and current_user.branch.strip():
            admin_branch_clean = current_user.branch.strip().lower()
            stmt = stmt.where(func.lower(func.trim(user_alias.branch)) == admin_branch_clean)

        if branch and branch.strip() and branch.strip().upper() != "ALL":
            b_clean = branch.strip().lower()
            stmt = stmt.where(func.lower(func.trim(user_alias.branch)) == b_clean)

        res = await session.execute(stmt)
        return list(res.scalars().all())

    @staticmethod
    async def approve_overtime(
        session: AsyncSession,
        attendance_id: uuid.UUID,
        admin_user: User,
    ) -> Attendance:
        """Approve an overtime / missed-checkout request (Admin & Super Admin only)."""
        if admin_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can approve overtime requests.",
            )

        stmt = (
            select(Attendance)
            .options(
                selectinload(Attendance.user).selectinload(User.schedule),
                selectinload(Attendance.approved_by),
            )
            .where(Attendance.id == attendance_id)
        )
        record = (await session.execute(stmt)).scalar_one_or_none()
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Attendance record not found.",
            )

        if admin_user.role == Role.ADMIN and admin_user.branch and admin_user.branch.strip():
            target_branch = (record.user.branch or "").strip().lower() if record.user else ""
            if target_branch != admin_user.branch.strip().lower():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Admins can only approve overtime for users in their branch ('{admin_user.branch}').",
                )

        now_utc = datetime.now(timezone.utc)
        record.overtime_status = "APPROVED"
        record.overtime_approved_by_id = admin_user.id
        record.overtime_approved_at = now_utc
        record.overtime_rejection_reason = None

        sched_checkout_dt = AttendanceService._get_scheduled_checkout_dt(record, record.user)
        if record.check_out_time and sched_checkout_dt and record.check_out_time > sched_checkout_dt:
            record.overtime_hours = round(
                (record.check_out_time - sched_checkout_dt).total_seconds() / 3600.0, 2
            )

        record.updated_at = now_utc
        await session.commit()
        await session.refresh(record)

        try:
            from app.services.notification_service import NotificationService
            await NotificationService.create(
                session=session,
                user_id=record.user_id,
                title="Overtime Approved",
                message=f"Your overtime request for {record.date} has been approved by {admin_user.full_name}.",
                notification_type="OVERTIME_APPROVAL_DECIDED",
                link="/attendance",
            )
        except Exception as ex:
            logger.error(f"Failed to create overtime approval notification: {ex}")

        await broadcaster.broadcast(
            "ATTENDANCE_UPDATED",
            {
                "action": "OVERTIME_APPROVED",
                "attendance_id": str(record.id),
                "user_id": str(record.user_id),
                "date": record.date,
                "overtime_status": "APPROVED",
                "overtime_hours": record.overtime_hours,
            },
        )
        return record

    @staticmethod
    async def reject_overtime(
        session: AsyncSession,
        attendance_id: uuid.UUID,
        admin_user: User,
        reason: Optional[str] = None,
    ) -> Attendance:
        """Reject an overtime request; marks user as checked out on scheduled time with 0 overtime."""
        if admin_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can reject overtime requests.",
            )

        stmt = (
            select(Attendance)
            .options(
                selectinload(Attendance.user).selectinload(User.schedule),
                selectinload(Attendance.approved_by),
            )
            .where(Attendance.id == attendance_id)
        )
        record = (await session.execute(stmt)).scalar_one_or_none()
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Attendance record not found.",
            )

        if admin_user.role == Role.ADMIN and admin_user.branch and admin_user.branch.strip():
            target_branch = (record.user.branch or "").strip().lower() if record.user else ""
            if target_branch != admin_user.branch.strip().lower():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Admins can only reject overtime for users in their branch ('{admin_user.branch}').",
                )

        now_utc = datetime.now(timezone.utc)
        clean_reason = reason.strip() if reason and reason.strip() else "Overtime not approved"
        record.overtime_status = "REJECTED"
        record.overtime_approved_by_id = admin_user.id
        record.overtime_approved_at = now_utc
        record.overtime_rejection_reason = clean_reason

        sched_checkout_dt = AttendanceService._get_scheduled_checkout_dt(record, record.user)
        if not sched_checkout_dt:
            sched_checkout_dt = record.check_out_time or record.check_in_time
        AttendanceService._finalize_on_time_checkout(
            record,
            sched_checkout_dt,
            f"[Auto Check-Out] Overtime rejected ({clean_reason}); marked checked out on scheduled time.",
        )

        record.updated_at = now_utc
        await session.commit()
        await session.refresh(record)

        try:
            from app.services.notification_service import NotificationService
            await NotificationService.create(
                session=session,
                user_id=record.user_id,
                title="Overtime Rejected",
                message=f"Your overtime request for {record.date} was rejected by {admin_user.full_name}. Marked checked out on time with no overtime.",
                notification_type="OVERTIME_APPROVAL_DECIDED",
                link="/attendance",
            )
        except Exception as ex:
            logger.error(f"Failed to create overtime rejection notification: {ex}")

        await broadcaster.broadcast(
            "ATTENDANCE_UPDATED",
            {
                "action": "OVERTIME_REJECTED",
                "attendance_id": str(record.id),
                "user_id": str(record.user_id),
                "date": record.date,
                "overtime_status": "REJECTED",
                "overtime_hours": 0.0,
            },
        )
        return record

    @staticmethod
    async def reject_check_in(
        session: AsyncSession,
        attendance_id: uuid.UUID,
        admin_user: User,
        reason: Optional[str] = None,
    ) -> Attendance:
        """Reject an off-network check-in request"""
        if admin_user.role == Role.STAFF:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Staff users cannot reject check-in requests.",
            )

        stmt = (
            select(Attendance)
            .options(selectinload(Attendance.user), selectinload(Attendance.approved_by))
            .where(Attendance.id == attendance_id)
        )
        record = (await session.execute(stmt)).scalar_one_or_none()
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Attendance record not found.",
            )

        was_checkout = bool(record.checkout_requires_approval and record.check_out_time)
        now_utc = datetime.now(timezone.utc)
        clean_reason = reason.strip() if reason and reason.strip() else "Off-network location not verified"
        record.approval_status = "REJECTED"
        record.requires_approval = False
        record.checkout_requires_approval = False
        record.rejection_reason = clean_reason
        record.approved_by_id = admin_user.id
        record.approved_at = now_utc
        record.status = AttendanceStatus.ON_LEAVE
        record.total_hours = 0.0
        record.overtime_hours = 0.0
        record.early_overtime_hours = 0.0
        if record.check_out_time is None:
            record.check_out_time = now_utc
            record.check_out_note = (
                f"{record.check_out_note} | [Check-In Rejected - Marked On Leave]"
                if record.check_out_note
                else "[Check-In Rejected - Marked On Leave]"
            )[-250:]
        if record.user:
            today_str = AttendanceService.get_today_date_str()
            if record.date == today_str:
                record.user.is_on_leave = True
                record.user.leave_date = record.date
                record.user.leave_reason = clean_reason
        record.updated_at = now_utc

        await session.commit()
        await session.refresh(record)

        # Notify the user
        try:
            from app.services.notification_service import NotificationService
            punch_label = "check-out" if was_checkout else "check-in"
            await NotificationService.create(
                session=session,
                user_id=record.user_id,
                title="Check-out Rejected" if was_checkout else "Check-in Rejected",
                message=f"Your off-network {punch_label} for {record.date} was rejected by {admin_user.full_name}. Reason: {clean_reason}",
                notification_type="CHECKIN_APPROVAL_DECIDED",
                link="/attendance",
            )
        except Exception as ex:
            logger.error(f"Failed to create check-in rejection notification: {ex}")

        await broadcaster.broadcast(
            "ATTENDANCE_UPDATED",
            {
                "action": "CHECKIN_REJECTED",
                "attendance_id": str(record.id),
                "user_id": str(record.user_id),
                "date": record.date,
                "approval_status": "REJECTED",
                "rejection_reason": clean_reason,
                "approved_by": admin_user.full_name,
            },
        )
        return record

    @staticmethod
    async def process_missed_checkouts(
        session: AsyncSession,
        now_local: Optional[datetime] = None,
    ) -> dict:
        """
        1. Midnight auto-checkout: Any unclosed attendance from a previous date (date < today)
           is automatically checked out at its scheduled checkout time with 0 overtime.
        2. Missed-checkout overtime request: Any active attendance for today past its scheduled
           checkout time with overtime_status == 'NONE' generates a PENDING overtime request
           assigned to Admins and Super Admins.
        """
        local_now = now_local or datetime.now().astimezone()
        today_str = local_now.strftime("%Y-%m-%d")
        now_utc = local_now.astimezone(timezone.utc)

        auto_closed_count = 0
        overtime_requested_count = 0

        # 1. Midnight auto-checkout for previous days still open
        past_stmt = (
            select(Attendance)
            .options(selectinload(Attendance.user).selectinload(User.schedule))
            .where(
                Attendance.check_out_time.is_(None),
                Attendance.date < today_str,
            )
        )
        past_records = (await session.execute(past_stmt)).scalars().all()
        for att in past_records:
            sched_dt = AttendanceService._get_scheduled_checkout_dt(att, att.user, tzinfo=local_now.tzinfo)
            if not sched_dt:
                sched_dt = att.check_in_time
            AttendanceService._finalize_on_time_checkout(
                att,
                sched_dt,
                "[Auto Check-Out] Missed check-out before midnight; marked checked out on time with no overtime.",
            )
            if att.overtime_status in ("NONE", "PENDING"):
                att.overtime_status = "AUTO_CLOSED"
                att.overtime_rejection_reason = "Missed check-out before 12:00 AM midnight; no overtime granted."
            att.updated_at = now_utc
            auto_closed_count += 1

        # 2. Today's active attendances past scheduled checkout time
        today_stmt = (
            select(Attendance)
            .options(selectinload(Attendance.user).selectinload(User.schedule))
            .where(
                Attendance.date == today_str,
                Attendance.check_in_time.isnot(None),
                Attendance.check_out_time.is_(None),
                Attendance.overtime_status == "NONE",
            )
        )
        today_records = (await session.execute(today_stmt)).scalars().all()
        pending_to_notify = []
        for att in today_records:
            u = att.user
            if not u:
                continue
            sched_dt = AttendanceService._get_scheduled_checkout_dt(att, u, tzinfo=local_now.tzinfo)
            if sched_dt and now_utc >= sched_dt:
                att.overtime_status = "PENDING"
                att.overtime_requested_at = now_utc
                att.updated_at = now_utc
                sched_out_str = att.schedule_check_out or (
                    u.check_out_time or (u.schedule.check_out_time if u.schedule else "")
                ) or ""
                pending_to_notify.append((u, att, sched_out_str))
                overtime_requested_count += 1

        if auto_closed_count > 0 or overtime_requested_count > 0:
            await session.commit()

        for u, att, sched_out_str in pending_to_notify:
            await AttendanceService._dispatch_overtime_notifications(
                session=session,
                user=u,
                record=att,
                sched_out_str=sched_out_str,
            )

        return {
            "auto_closed": auto_closed_count,
            "overtime_requested": overtime_requested_count,
        }

    @staticmethod
    async def list_pending_overtime_approvals(
        session: AsyncSession,
        current_user: User,
        branch: Optional[str] = None,
    ) -> List[Attendance]:
        """List all attendance records with PENDING overtime / auto-checkout requests (Admin & Super Admin only)."""
        if current_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can view overtime approval requests.",
            )

        user_alias = aliased(User)
        stmt = (
            select(Attendance)
            .join(user_alias, Attendance.user_id == user_alias.id)
            .options(
                selectinload(Attendance.user).selectinload(User.schedule),
                selectinload(Attendance.approved_by),
            )
            .where(Attendance.overtime_status == "PENDING")
            .order_by(desc(Attendance.overtime_requested_at), desc(Attendance.check_in_time))
        )

        if current_user.role == Role.ADMIN and current_user.branch and current_user.branch.strip():
            admin_branch_clean = current_user.branch.strip().lower()
            stmt = stmt.where(func.lower(func.trim(user_alias.branch)) == admin_branch_clean)

        if branch and branch.strip() and branch.strip().upper() != "ALL":
            b_clean = branch.strip().lower()
            stmt = stmt.where(func.lower(func.trim(user_alias.branch)) == b_clean)

        res = await session.execute(stmt)
        return list(res.scalars().all())

    @staticmethod
    async def approve_overtime(
        session: AsyncSession,
        attendance_id: uuid.UUID,
        admin_user: User,
    ) -> Attendance:
        """Approve an overtime / missed-checkout request (Admin & Super Admin only)."""
        if admin_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can approve overtime requests.",
            )

        stmt = (
            select(Attendance)
            .options(
                selectinload(Attendance.user).selectinload(User.schedule),
                selectinload(Attendance.approved_by),
            )
            .where(Attendance.id == attendance_id)
        )
        record = (await session.execute(stmt)).scalar_one_or_none()
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Attendance record not found.",
            )

        if admin_user.role == Role.ADMIN and admin_user.branch and admin_user.branch.strip():
            target_branch = (record.user.branch or "").strip().lower() if record.user else ""
            if target_branch != admin_user.branch.strip().lower():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Admins can only approve overtime for users in their branch ('{admin_user.branch}').",
                )

        now_utc = datetime.now(timezone.utc)
        record.overtime_status = "APPROVED"
        record.overtime_approved_by_id = admin_user.id
        record.overtime_approved_at = now_utc
        record.overtime_rejection_reason = None

        sched_checkout_dt = AttendanceService._get_scheduled_checkout_dt(record, record.user)
        if record.check_out_time and sched_checkout_dt and record.check_out_time > sched_checkout_dt:
            record.overtime_hours = round(
                (record.check_out_time - sched_checkout_dt).total_seconds() / 3600.0, 2
            )

        record.updated_at = now_utc
        await session.commit()
        await session.refresh(record)

        try:
            from app.services.notification_service import NotificationService
            await NotificationService.create(
                session=session,
                user_id=record.user_id,
                title="Overtime Approved",
                message=f"Your overtime request for {record.date} has been approved by {admin_user.full_name}.",
                notification_type="OVERTIME_APPROVAL_DECIDED",
                link="/attendance",
            )
        except Exception as ex:
            logger.error(f"Failed to create overtime approval notification: {ex}")

        await broadcaster.broadcast(
            "ATTENDANCE_UPDATED",
            {
                "action": "OVERTIME_APPROVED",
                "attendance_id": str(record.id),
                "user_id": str(record.user_id),
                "date": record.date,
                "overtime_status": "APPROVED",
                "overtime_hours": record.overtime_hours,
            },
        )
        return record

    @staticmethod
    async def reject_overtime(
        session: AsyncSession,
        attendance_id: uuid.UUID,
        admin_user: User,
        reason: Optional[str] = None,
    ) -> Attendance:
        """Reject an overtime request; marks user as checked out on scheduled time with 0 overtime."""
        if admin_user.role not in [Role.SUPER_ADMIN, Role.ADMIN]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can reject overtime requests.",
            )

        stmt = (
            select(Attendance)
            .options(
                selectinload(Attendance.user).selectinload(User.schedule),
                selectinload(Attendance.approved_by),
            )
            .where(Attendance.id == attendance_id)
        )
        record = (await session.execute(stmt)).scalar_one_or_none()
        if not record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Attendance record not found.",
            )

        if admin_user.role == Role.ADMIN and admin_user.branch and admin_user.branch.strip():
            target_branch = (record.user.branch or "").strip().lower() if record.user else ""
            if target_branch != admin_user.branch.strip().lower():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Admins can only reject overtime for users in their branch ('{admin_user.branch}').",
                )

        now_utc = datetime.now(timezone.utc)
        clean_reason = reason.strip() if reason and reason.strip() else "Overtime not approved"
        record.overtime_status = "REJECTED"
        record.overtime_approved_by_id = admin_user.id
        record.overtime_approved_at = now_utc
        record.overtime_rejection_reason = clean_reason

        sched_checkout_dt = AttendanceService._get_scheduled_checkout_dt(record, record.user)
        if not sched_checkout_dt:
            sched_checkout_dt = record.check_out_time or record.check_in_time
        AttendanceService._finalize_on_time_checkout(
            record,
            sched_checkout_dt,
            f"[Auto Check-Out] Overtime rejected ({clean_reason}); marked checked out on scheduled time.",
        )

        record.updated_at = now_utc
        await session.commit()
        await session.refresh(record)

        try:
            from app.services.notification_service import NotificationService
            await NotificationService.create(
                session=session,
                user_id=record.user_id,
                title="Overtime Rejected",
                message=f"Your overtime request for {record.date} was rejected by {admin_user.full_name}. Marked checked out on time with no overtime.",
                notification_type="OVERTIME_APPROVAL_DECIDED",
                link="/attendance",
            )
        except Exception as ex:
            logger.error(f"Failed to create overtime rejection notification: {ex}")

        await broadcaster.broadcast(
            "ATTENDANCE_UPDATED",
            {
                "action": "OVERTIME_REJECTED",
                "attendance_id": str(record.id),
                "user_id": str(record.user_id),
                "date": record.date,
                "overtime_status": "REJECTED",
                "overtime_hours": 0.0,
            },
        )
        return record

    _qr_table_ready: bool = False

    @staticmethod
    async def _ensure_qr_table(session: AsyncSession) -> None:
        if AttendanceService._qr_table_ready:
            return
        await session.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS checkin_qr_configs (
                    id UUID PRIMARY KEY,
                    branch_name VARCHAR(100) UNIQUE,
                    qr_mode VARCHAR(20) NOT NULL DEFAULT 'DAILY',
                    token VARCHAR(128) NOT NULL UNIQUE,
                    active_date VARCHAR(10),
                    updated_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                """
            )
        )
        await session.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_checkin_qr_configs_token ON checkin_qr_configs (token);"
            )
        )
        await session.commit()
        AttendanceService._qr_table_ready = True

    @staticmethod
    def _resolve_qr_branch(current_user: User, branch_name: str | None = None) -> str | None:
        if current_user.role == Role.SUPER_ADMIN:
            cleaned = (branch_name or "").strip()
            return cleaned or None
        user_branch = (current_user.branch or "").strip()
        return user_branch or None

    @staticmethod
    async def get_or_create_checkin_qr(
        session: AsyncSession,
        current_user: User,
        branch_name: str | None = None,
    ) -> CheckinQrConfig:
        if current_user.role not in (Role.SUPER_ADMIN, Role.ADMIN):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can view or manage check-in QR codes.",
            )

        await AttendanceService._ensure_qr_table(session)
        resolved_branch = AttendanceService._resolve_qr_branch(current_user, branch_name)
        today_str = AttendanceService.get_today_date_str()

        if resolved_branch is None:
            stmt = select(CheckinQrConfig).where(CheckinQrConfig.branch_name.is_(None))
        else:
            stmt = select(CheckinQrConfig).where(CheckinQrConfig.branch_name == resolved_branch)

        result = await session.execute(stmt)
        config = result.scalars().first()

        if not config:
            config = CheckinQrConfig(
                branch_name=resolved_branch,
                qr_mode="DAILY",
                token=secrets.token_urlsafe(24),
                active_date=today_str,
                updated_by_id=current_user.id,
            )
            session.add(config)
            await session.commit()
            await session.refresh(config)
            return config

        if config.qr_mode == "DAILY" and config.active_date != today_str:
            config.token = secrets.token_urlsafe(24)
            config.active_date = today_str
            config.updated_by_id = current_user.id
            await session.commit()
            await session.refresh(config)

        return config

    @staticmethod
    async def update_checkin_qr_mode(
        session: AsyncSession,
        current_user: User,
        qr_mode: str,
        branch_name: str | None = None,
    ) -> CheckinQrConfig:
        if current_user.role not in (Role.SUPER_ADMIN, Role.ADMIN):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can update QR code settings.",
            )

        normalized_mode = (qr_mode or "").strip().upper()
        if normalized_mode not in ("DAILY", "PERMANENT"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="qr_mode must be either 'DAILY' or 'PERMANENT'.",
            )

        config = await AttendanceService.get_or_create_checkin_qr(
            session=session,
            current_user=current_user,
            branch_name=branch_name,
        )
        today_str = AttendanceService.get_today_date_str()
        mode_changed = config.qr_mode != normalized_mode
        config.qr_mode = normalized_mode
        config.updated_by_id = current_user.id

        if normalized_mode == "DAILY" and (mode_changed or config.active_date != today_str):
            config.token = secrets.token_urlsafe(24)
            config.active_date = today_str

        await session.commit()
        await session.refresh(config)
        return config

    @staticmethod
    async def regenerate_checkin_qr(
        session: AsyncSession,
        current_user: User,
        branch_name: str | None = None,
    ) -> CheckinQrConfig:
        if current_user.role not in (Role.SUPER_ADMIN, Role.ADMIN):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Admins and Super Admins can generate a new QR code.",
            )

        config = await AttendanceService.get_or_create_checkin_qr(
            session=session,
            current_user=current_user,
            branch_name=branch_name,
        )
        config.token = secrets.token_urlsafe(24)
        config.active_date = AttendanceService.get_today_date_str()
        config.updated_by_id = current_user.id
        await session.commit()
        await session.refresh(config)
        return config

    @staticmethod
    def _extract_qr_token(raw_value: str) -> str:
        text_val = (raw_value or "").strip()
        if not text_val:
            return ""
        if "://" in text_val or "?" in text_val:
            try:
                parsed = urlparse(text_val)
                qs = parse_qs(parsed.query)
                if "qr" in qs and qs["qr"]:
                    return qs["qr"][0].strip()
                if "token" in qs and qs["token"]:
                    return qs["token"][0].strip()
            except Exception:
                pass
        if text_val.startswith("LITTAD_QR:"):
            return text_val[len("LITTAD_QR:"):].strip()
        return text_val

    @staticmethod
    async def check_in_with_qr(
        session: AsyncSession,
        user: User,
        qr_token: str,
        note: Optional[str] = None,
        ip_address: Optional[str] = None,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
        accuracy: Optional[float] = None,
        is_mock_location: bool = False,
        mock_reason: Optional[str] = None,
        speed: Optional[float] = None,
    ) -> Attendance:
        await AttendanceService._ensure_qr_table(session)
        extracted = AttendanceService._extract_qr_token(qr_token)
        if not extracted:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or empty QR code.",
            )

        result = await session.execute(
            select(CheckinQrConfig).where(CheckinQrConfig.token == extracted)
        )
        config = result.scalars().first()
        if not config:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired check-in QR code. Please scan the latest QR code.",
            )

        today_str = AttendanceService.get_today_date_str()
        if config.qr_mode == "DAILY" and config.active_date != today_str:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This daily QR code has expired. Please scan today's QR code.",
            )

        if config.branch_name and (user.branch or "").strip().lower() != config.branch_name.strip().lower():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"This QR code is only valid for branch '{config.branch_name}'.",
            )

        return await AttendanceService.check_in(
            session=session,
            user=user,
            note=note,
            ip_address=ip_address,
            latitude=latitude,
            longitude=longitude,
            accuracy=accuracy,
            is_mock_location=is_mock_location,
            mock_reason=mock_reason,
            speed=speed,
            qr_verified=True,
        )
