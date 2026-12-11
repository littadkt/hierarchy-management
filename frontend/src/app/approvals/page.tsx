"use client";

import React, { useEffect, useState, useMemo, useRef } from "react";
import {
  ShieldAlert,
  CheckCircle2,
  XCircle,
  AlertCircle,
  ArrowUpDown,
  ArrowUp,
  ArrowDown,
  Search,
  Calendar,
  UserCheck,
  X,
  Filter,
  RotateCcw,
  Users,
  MapPin,
  ExternalLink,
  Wifi,
  CheckSquare,
  LogIn,
  Check,
  Building2,
  Clock,
  Loader2,
} from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { useRealtimeEvent } from "@/context/RealtimeContext";
import { approvalsApi, attendanceApi, leaveRequestsApi, usersApi, branchesApi, getErrorMessage } from "@/lib/api";
import { Task, UserBrief, AttendanceRecord, Branch, Role, ApprovalPendingContext, LeaveRequest } from "@/lib/types";
import { ProtectedRoute } from "@/components/ProtectedRoute";
import { RoleBadge } from "@/components/RoleBadge";
import { TaskDetailModal } from "@/components/TaskDetailModal";
import { getGoogleMapsUrl } from "@/lib/geolocation";

function toLocalDateStr(dateVal?: string | null): string {
  if (!dateVal) return "";
  try {
    const d = new Date(dateVal);
    if (isNaN(d.getTime())) return "";
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  } catch {
    return "";
  }
}

type SortField = "date" | "approver" | "due_date" | "created_at";
type SortOrder = "asc" | "desc";

export default function ApprovalsPage() {
  const { user } = useAuth();
  const [tasks, setTasks] = useState<Task[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Sorting and filtering state
  const [sortBy, setSortBy] = useState<SortField>("date");
  const [sortOrder, setSortOrder] = useState<SortOrder>("desc");
  const [searchQuery, setSearchQuery] = useState("");
  const [branchFilter, setBranchFilter] = useState("");
  const [submittedByFilter, setSubmittedByFilter] = useState("");
  const [priorityFilter, setPriorityFilter] = useState("");
  const [submittedDateFilter, setSubmittedDateFilter] = useState("");
  const [activeDatePreset, setActiveDatePreset] = useState<string>("");
  const [approverFilter, setApproverFilter] = useState("");

  const [branches, setBranches] = useState<Branch[]>([]);
  const [usersList, setUsersList] = useState<UserBrief[]>([]);

  // Main Tab State: Tasks vs Check-ins vs Overtime vs Leaves
  const [activeMainTab, setActiveMainTab] = useState<"TASKS" | "CHECKINS" | "OVERTIME" | "LEAVES">("TASKS");

  // Check-in approvals state
  const [checkinApprovals, setCheckinApprovals] = useState<AttendanceRecord[]>([]);
  const [loadingCheckins, setLoadingCheckins] = useState(false);
  const [activeCheckin, setActiveCheckin] = useState<AttendanceRecord | null>(null);
  const [checkinDecision, setCheckinDecision] = useState<"APPROVE" | "REJECT">("APPROVE");
  const [checkinReason, setCheckinReason] = useState("");
  const [checkinSubmitting, setCheckinSubmitting] = useState(false);

  // Overtime approvals state (Admin & Super Admin only)
  const [overtimeApprovals, setOvertimeApprovals] = useState<AttendanceRecord[]>([]);
  const [loadingOvertime, setLoadingOvertime] = useState(false);
  const [activeOvertime, setActiveOvertime] = useState<AttendanceRecord | null>(null);
  const [overtimeDecision, setOvertimeDecision] = useState<"APPROVE" | "REJECT">("APPROVE");
  const [overtimeReason, setOvertimeReason] = useState("");
  const [overtimeSubmitting, setOvertimeSubmitting] = useState(false);

  // Leave requests state (Admin & Super Admin only)
  const [leaveRequests, setLeaveRequests] = useState<LeaveRequest[]>([]);
  const [loadingLeaves, setLoadingLeaves] = useState(false);
  const [activeLeaveReq, setActiveLeaveReq] = useState<LeaveRequest | null>(null);
  const [leaveReqDecision, setLeaveReqDecision] = useState<"APPROVE" | "REJECT">("APPROVE");
  const [leaveReqReason, setLeaveReqReason] = useState("");
  const [leaveReqSubmitting, setLeaveReqSubmitting] = useState(false);

  // Selected for decision
  const [activeTask, setActiveTask] = useState<Task | null>(null);
  const [decisionAction, setDecisionAction] = useState<"APPROVE" | "REJECT">("APPROVE");
  const [decisionNotes, setDecisionNotes] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [selectedDetailId, setSelectedDetailId] = useState<string | null>(null);
  const [pendingContext, setPendingContext] = useState<ApprovalPendingContext | null>(null);
  const [loadingPendingContext, setLoadingPendingContext] = useState(false);
  const [pendingContextError, setPendingContextError] = useState<string | null>(null);

  const loadApprovals = async (silent = false) => {
    if (user?.role === "STAFF") {
      setTasks([]);
      setLoading(false);
      return;
    }
    if (!silent) setLoading(true);
    setError(null);
    try {
      const data = await approvalsApi.getPending({
        sort_by: sortBy,
        order: sortOrder,
        branch: branchFilter || undefined,
        submitted_by_id: submittedByFilter || undefined,
        priority: priorityFilter || undefined,
        submitted_date: submittedDateFilter || undefined,
        approver_id: approverFilter || undefined,
      });
      setTasks(data);
    } catch (err) {
      if (!silent) setError(getErrorMessage(err));
    } finally {
      if (!silent) setLoading(false);
    }
  };

  useEffect(() => {
    if (user && user.role !== "STAFF") {
      loadApprovals();
    }
  }, [user, sortBy, sortOrder, branchFilter, submittedByFilter, priorityFilter, submittedDateFilter, approverFilter]);

  // Load active branches
  useEffect(() => {
    branchesApi
      .list(true)
      .then((data) => setBranches(data))
      .catch((err) => console.error("Failed to load branches:", err));
  }, []);

  // Load assignable / company users for filters
  useEffect(() => {
    if (user && user.role !== "STAFF") {
      const fetchUsers =
        user.role === "SUPER_ADMIN" || user.role === "ADMIN"
          ? usersApi.list().then((list) => list as unknown as UserBrief[])
          : usersApi.getAssignable();

      fetchUsers
        .then((data) => {
          const sorted = [...data].sort((a, b) => a.full_name.localeCompare(b.full_name));
          setUsersList(sorted);
        })
        .catch((err) => {
          console.error("Failed to load users for approvals filter:", err);
        });
    }
  }, [user]);

  // Check for tab query parameter in URL (?tab=checkins or ?tab=overtime)
  useEffect(() => {
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      const tabParam = params.get("tab");
      if (tabParam === "checkins") {
        setActiveMainTab("CHECKINS");
      } else if (tabParam === "overtime") {
        setActiveMainTab("OVERTIME");
      } else if (tabParam === "leaves") {
        setActiveMainTab("LEAVES");
      }
    }
  }, []);

  const loadLeaveRequests = async (silent = false) => {
    if (!user || !["SUPER_ADMIN", "ADMIN"].includes(user.role)) return;
    if (!silent) setLoadingLeaves(true);
    try {
      const data = await leaveRequestsApi.getPending({
        branch: branchFilter || undefined,
      });
      setLeaveRequests(data);
    } catch (err) {
      console.error("Failed to load leave requests:", err);
    } finally {
      if (!silent) setLoadingLeaves(false);
    }
  };

  const loadOvertime = async (silent = false) => {
    if (!user || !["SUPER_ADMIN", "ADMIN"].includes(user.role)) return;
    if (!silent) setLoadingOvertime(true);
    try {
      const data = await attendanceApi.getPendingOvertimeApprovals({
        branch: branchFilter || undefined,
      });
      setOvertimeApprovals(data);
    } catch (err) {
      console.error("Failed to load overtime approvals:", err);
    } finally {
      if (!silent) setLoadingOvertime(false);
    }
  };

  const loadCheckins = async (silent = false) => {
    if (!user || user.role === "STAFF") return;
    if (!silent) setLoadingCheckins(true);
    try {
      const data = await attendanceApi.getPendingApprovals({
        branch: branchFilter || undefined,
      });
      setCheckinApprovals(data);
    } catch (err) {
      console.error("Failed to load checkin approvals:", err);
    } finally {
      if (!silent) setLoadingCheckins(false);
    }
  };

  useEffect(() => {
    if (user && user.role !== "STAFF") {
      loadCheckins();
    }
    if (user && ["SUPER_ADMIN", "ADMIN"].includes(user.role)) {
      loadOvertime();
      loadLeaveRequests();
    }
  }, [user, branchFilter]);

  useEffect(() => {
    if (activeMainTab === "CHECKINS" && user && user.role !== "STAFF") {
      loadCheckins(true);
    }
    if (activeMainTab === "OVERTIME" && user && ["SUPER_ADMIN", "ADMIN"].includes(user.role)) {
      loadOvertime(true);
    }
    if (activeMainTab === "LEAVES" && user && ["SUPER_ADMIN", "ADMIN"].includes(user.role)) {
      loadLeaveRequests(true);
    }
  }, [activeMainTab, user]);

  const approvalsDebounceRef = useRef<NodeJS.Timeout | null>(null);

  useRealtimeEvent(
    [
      "APPROVAL_STATUS_UPDATED",
      "TASK_STATUS_UPDATED",
      "CHECKIN_APPROVAL_REQUESTED",
      "OVERTIME_APPROVAL_REQUESTED",
      "LEAVE_REQUEST_CREATED",
      "LEAVE_REQUEST_UPDATED",
      "ATTENDANCE_UPDATED",
      "RESYNC",
    ],
    () => {
      if (approvalsDebounceRef.current) {
        clearTimeout(approvalsDebounceRef.current);
      }
      approvalsDebounceRef.current = setTimeout(() => {
        loadApprovals(true);
        loadCheckins(true);
        loadOvertime(true);
        loadLeaveRequests(true);
      }, 300);
    }
  );

  const handleLeaveReqDecisionSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeLeaveReq) return;
    setLeaveReqSubmitting(true);
    setError(null);
    try {
      if (leaveReqDecision === "APPROVE") {
        await leaveRequestsApi.approve(activeLeaveReq.id);
      } else {
        await leaveRequestsApi.reject(activeLeaveReq.id, leaveReqReason.trim() || undefined);
      }
      setActiveLeaveReq(null);
      setLeaveReqReason("");
      await loadLeaveRequests();
    } catch (err) {
      setError(getErrorMessage(err));
    } finally {
      setLeaveReqSubmitting(false);
    }
  };

  const handleOvertimeDecisionSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeOvertime) return;
    setOvertimeSubmitting(true);
    setError(null);
    try {
      if (overtimeDecision === "APPROVE") {
        await attendanceApi.approveOvertime(activeOvertime.id);
      } else {
        await attendanceApi.rejectOvertime(activeOvertime.id, overtimeReason.trim() || undefined);
      }
      setActiveOvertime(null);
      setOvertimeReason("");
      await loadOvertime();
    } catch (err) {
      setError(getErrorMessage(err));
    } finally {
      setOvertimeSubmitting(false);
    }
  };

  const handleCheckinDecisionSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeCheckin) return;
    setCheckinSubmitting(true);
    setError(null);
    try {
      if (checkinDecision === "APPROVE") {
        await attendanceApi.approveCheckIn(activeCheckin.id);
      } else {
        await attendanceApi.rejectCheckIn(activeCheckin.id, checkinReason.trim() || undefined);
      }
      setActiveCheckin(null);
      setCheckinReason("");
      await loadCheckins();
    } catch (err) {
      setError(getErrorMessage(err));
    } finally {
      setCheckinSubmitting(false);
    }
  };

  const handleOpenTaskDecision = async (t: Task, action: "APPROVE" | "REJECT") => {
    setActiveTask(t);
    setDecisionAction(action);
    setDecisionNotes("");
    setPendingContext(null);
    setPendingContextError(null);

    if (action === "APPROVE" && user?.role === "SUPER_ADMIN") {
      setLoadingPendingContext(true);
      try {
        const ctx = await approvalsApi.getPendingContext(t.id);
        setPendingContext(ctx);
      } catch (err) {
        console.error("Failed to load approval pending context:", err);
        setPendingContextError(getErrorMessage(err));
      } finally {
        setLoadingPendingContext(false);
      }
    }
  };

  const handleDecisionSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeTask) return;
    setSubmitting(true);
    setError(null);
    try {
      await approvalsApi.decide(activeTask.id, decisionAction, decisionNotes);
      setActiveTask(null);
      setPendingContext(null);
      setDecisionNotes("");
      await loadApprovals();
    } catch (err) {
      setError(getErrorMessage(err));
    } finally {
      setSubmitting(false);
    }
  };

  const handleSortToggle = (field: SortField) => {
    if (sortBy === field) {
      setSortOrder((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortBy(field);
      setSortOrder(field === "approver" ? "asc" : "desc");
    }
  };

  // Available branches extracted from active branches, users, and tasks
  const availableBranches = useMemo(() => {
    const set = new Set<string>();
    branches.forEach((b) => {
      if (b.name) set.add(b.name.trim());
    });
    usersList.forEach((u) => {
      if (u.branch) set.add(u.branch.trim());
    });
    tasks.forEach((t) => {
      if (t.assigned_to?.branch) set.add(t.assigned_to.branch.trim());
      if (t.created_by?.branch) set.add(t.created_by.branch.trim());
      if (t.approver?.branch) set.add(t.approver.branch.trim());
    });
    checkinApprovals.forEach((rec) => {
      if (rec.user?.branch) set.add(rec.user.branch.trim());
    });
    return Array.from(set).filter(Boolean).sort((a, b) => a.localeCompare(b));
  }, [branches, usersList, tasks, checkinApprovals]);

  // When branch filter changes, reset submitter/approver filters if they don't belong to the newly selected branch
  const handleBranchChange = (newBranch: string) => {
    setBranchFilter(newBranch);
    if (newBranch) {
      const bTarget = newBranch.trim().toLowerCase();
      if (submittedByFilter) {
        const u = usersList.find((x) => x.id === submittedByFilter);
        if (u && (u.branch || "").trim().toLowerCase() !== bTarget) {
          setSubmittedByFilter("");
        }
      }
      if (approverFilter) {
        const u = usersList.find((x) => x.id === approverFilter);
        if (u && (u.branch || "").trim().toLowerCase() !== bTarget) {
          setApproverFilter("");
        }
      }
    }
  };

  // Submitter options (filtered by selected branch if branchFilter is set)
  const submitterOptions = useMemo(() => {
    const map = new Map<string, { id: string; name: string; role?: string; branch?: string | null }>();
    const bTarget = branchFilter.trim().toLowerCase();

    const getBranch = (id: string, directBranch?: string | null) => {
      if (directBranch) return directBranch;
      const found = usersList.find((u) => u.id === id);
      return found?.branch || null;
    };

    tasks.forEach((t) => {
      if (t.assigned_to) {
        const b = getBranch(t.assigned_to.id, t.assigned_to.branch);
        if (!branchFilter || (b && b.trim().toLowerCase() === bTarget)) {
          map.set(t.assigned_to.id, {
            id: t.assigned_to.id,
            name: t.assigned_to.full_name,
            role: t.assigned_to.role,
            branch: b,
          });
        }
      }
      if (t.created_by) {
        const b = getBranch(t.created_by.id, t.created_by.branch);
        if (!branchFilter || (b && b.trim().toLowerCase() === bTarget)) {
          map.set(t.created_by.id, {
            id: t.created_by.id,
            name: t.created_by.full_name,
            role: t.created_by.role,
            branch: b,
          });
        }
      }
    });

    usersList.forEach((u) => {
      const b = u.branch || null;
      if (!branchFilter || (b && b.trim().toLowerCase() === bTarget)) {
        if (!map.has(u.id)) {
          map.set(u.id, { id: u.id, name: u.full_name, role: u.role, branch: b });
        }
      }
    });

    return Array.from(map.values()).sort((a, b) => a.name.localeCompare(b.name));
  }, [tasks, usersList, branchFilter]);

  // Approver options (filtered by selected branch if branchFilter is set)
  const approverOptions = useMemo(() => {
    const map = new Map<string, { id: string; name: string; role?: string; branch?: string | null }>();
    const bTarget = branchFilter.trim().toLowerCase();

    const getBranch = (id: string, directBranch?: string | null) => {
      if (directBranch) return directBranch;
      const found = usersList.find((u) => u.id === id);
      return found?.branch || null;
    };

    tasks.forEach((t) => {
      if (t.approver) {
        const b = getBranch(t.approver.id, t.approver.branch);
        if (!branchFilter || (b && b.trim().toLowerCase() === bTarget)) {
          map.set(t.approver.id, {
            id: t.approver.id,
            name: t.approver.full_name,
            role: t.approver.role,
            branch: b,
          });
        }
      }
    });

    usersList.forEach((u) => {
      if (
        u.role === "SUPER_ADMIN" ||
        u.role === "ADMIN" ||
        u.role === "IN_CHARGE" ||
        u.role === "TEAM_LEADER"
      ) {
        const b = u.branch || null;
        if (!branchFilter || (b && b.trim().toLowerCase() === bTarget)) {
          if (!map.has(u.id)) {
            map.set(u.id, { id: u.id, name: u.full_name, role: u.role, branch: b });
          }
        }
      }
    });

    return Array.from(map.values()).sort((a, b) => a.name.localeCompare(b.name));
  }, [tasks, usersList, branchFilter]);

  const hasActiveFilters = Boolean(
    branchFilter ||
    searchQuery ||
    submittedByFilter ||
    priorityFilter ||
    submittedDateFilter ||
    approverFilter
  );

  const resetAllFilters = () => {
    setBranchFilter("");
    setSearchQuery("");
    setSubmittedByFilter("");
    setPriorityFilter("");
    setSubmittedDateFilter("");
    setActiveDatePreset("");
    setApproverFilter("");
  };

  // Instant client-side filtering and sorting for tasks
  const filteredAndSortedTasks = useMemo(() => {
    let list = [...tasks];

    // Filter by Branch
    if (branchFilter) {
      const bTarget = branchFilter.trim().toLowerCase();
      list = list.filter((t) => {
        const assignBranch = (t.assigned_to?.branch || "").trim().toLowerCase();
        const createBranch = (t.created_by?.branch || "").trim().toLowerCase();
        const approverBranch = (t.approver?.branch || "").trim().toLowerCase();

        let userAssigneeBranch = "";
        let userCreatorBranch = "";
        if (!assignBranch && t.assigned_to_id) {
          const u = usersList.find((x) => x.id === t.assigned_to_id);
          userAssigneeBranch = (u?.branch || "").trim().toLowerCase();
        }
        if (!createBranch && t.created_by_id) {
          const u = usersList.find((x) => x.id === t.created_by_id);
          userCreatorBranch = (u?.branch || "").trim().toLowerCase();
        }

        return (
          assignBranch === bTarget ||
          createBranch === bTarget ||
          approverBranch === bTarget ||
          userAssigneeBranch === bTarget ||
          userCreatorBranch === bTarget
        );
      });
    }

    // Search query
    if (searchQuery.trim()) {
      const q = searchQuery.toLowerCase().trim();
      list = list.filter(
        (t) =>
          t.title.toLowerCase().includes(q) ||
          t.description?.toLowerCase().includes(q) ||
          t.assigned_to?.full_name?.toLowerCase().includes(q) ||
          t.created_by?.full_name?.toLowerCase().includes(q) ||
          t.approver?.full_name?.toLowerCase().includes(q) ||
          t.priority.toLowerCase().includes(q)
      );
    }

    // Filter by Submitted By
    if (submittedByFilter) {
      list = list.filter(
        (t) =>
          t.assigned_to_id === submittedByFilter ||
          t.assigned_to?.id === submittedByFilter ||
          t.created_by_id === submittedByFilter ||
          t.created_by?.id === submittedByFilter
      );
    }

    // Filter by Priority
    if (priorityFilter) {
      list = list.filter((t) => t.priority.toUpperCase() === priorityFilter.toUpperCase());
    }

    // Filter by Submitted Date
    if (submittedDateFilter) {
      list = list.filter((t) => {
        const submittedStr = toLocalDateStr(t.updated_at || t.created_at);
        return (
          submittedStr === submittedDateFilter ||
          (t.updated_at && t.updated_at.startsWith(submittedDateFilter)) ||
          (t.created_at && t.created_at.startsWith(submittedDateFilter))
        );
      });
    }

    // Filter by Designated Approver
    if (approverFilter) {
      list = list.filter(
        (t) => t.approver_id === approverFilter || t.approver?.id === approverFilter
      );
    }

    // Sort
    list.sort((a, b) => {
      let comparison = 0;
      if (sortBy === "approver") {
        const nameA = a.approver?.full_name || "";
        const nameB = b.approver?.full_name || "";
        comparison = nameA.localeCompare(nameB);
      } else if (sortBy === "due_date") {
        const dateA = a.due_date ? new Date(a.due_date).getTime() : 0;
        const dateB = b.due_date ? new Date(b.due_date).getTime() : 0;
        comparison = dateA - dateB;
      } else if (sortBy === "created_at") {
        const dateA = a.created_at ? new Date(a.created_at).getTime() : 0;
        const dateB = b.created_at ? new Date(b.created_at).getTime() : 0;
        comparison = dateA - dateB;
      } else {
        // "date" (submission / updated_at)
        const dateA = a.updated_at
          ? new Date(a.updated_at).getTime()
          : a.created_at
          ? new Date(a.created_at).getTime()
          : 0;
        const dateB = b.updated_at
          ? new Date(b.updated_at).getTime()
          : b.created_at
          ? new Date(b.created_at).getTime()
          : 0;
        comparison = dateA - dateB;
      }
      return sortOrder === "asc" ? comparison : -comparison;
    });

    return list;
  }, [tasks, usersList, branchFilter, sortBy, sortOrder, searchQuery, submittedByFilter, priorityFilter, submittedDateFilter, approverFilter]);

  // Filter check-in approvals by branch
  const filteredCheckins = useMemo(() => {
    let list = [...checkinApprovals];
    if (branchFilter) {
      const bTarget = branchFilter.trim().toLowerCase();
      list = list.filter((rec) => {
        const recBranch = (rec.user?.branch || "").trim().toLowerCase();
        return recBranch === bTarget;
      });
    }
    return list;
  }, [checkinApprovals, branchFilter]);

  const filteredOvertime = useMemo(() => {
    let list = [...overtimeApprovals];
    if (branchFilter) {
      const bTarget = branchFilter.trim().toLowerCase();
      list = list.filter((rec) => {
        const recBranch = (rec.user?.branch || "").trim().toLowerCase();
        return recBranch === bTarget;
      });
    }
    return list;
  }, [overtimeApprovals, branchFilter]);

  const filteredLeaves = useMemo(() => {
    let list = [...leaveRequests];
    if (branchFilter) {
      const bTarget = branchFilter.trim().toLowerCase();
      list = list.filter((rec) => {
        const recBranch = (rec.user?.branch || "").trim().toLowerCase();
        return recBranch === bTarget;
      });
    }
    return list;
  }, [leaveRequests, branchFilter]);

  return (
    <ProtectedRoute>
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 dark:text-white flex items-center gap-2">
            <ShieldAlert className="w-6 h-6 text-amber-500" />
            <span>Higher-Level Approvals Queue</span>
          </h1>
          <p className="text-xs text-slate-500">
            Review and approve tasks and off-network employee check-ins
          </p>
        </div>

        {/* Navigation Tabs (Tasks vs Check-in Approvals) */}
        <div className="flex flex-wrap sm:flex-nowrap items-center gap-2 border-b border-slate-200 dark:border-slate-800 pb-2 overflow-x-auto">
          <button
            type="button"
            onClick={() => setActiveMainTab("TASKS")}
            className={`flex items-center gap-2 px-4 py-2.5 rounded-xl font-bold text-xs transition cursor-pointer ${
              activeMainTab === "TASKS"
                ? "bg-indigo-600 text-white shadow-md shadow-indigo-600/20"
                : "bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-700"
            }`}
          >
            <CheckSquare className="w-4 h-4" />
            <span>Task Approvals</span>
            <span
              className={`px-1.5 py-0.5 rounded-full text-[10px] ${
                activeMainTab === "TASKS"
                  ? "bg-white/20 text-white font-bold"
                  : "bg-slate-200 dark:bg-slate-700 text-slate-700 dark:text-slate-300"
              }`}
            >
              {filteredAndSortedTasks.length}
            </span>
          </button>

          {user?.role !== "STAFF" && (
            <button
              type="button"
              onClick={() => setActiveMainTab("CHECKINS")}
              className={`flex items-center gap-2 px-4 py-2.5 rounded-xl font-bold text-xs transition cursor-pointer ${
                activeMainTab === "CHECKINS"
                  ? "bg-indigo-600 text-white shadow-md shadow-indigo-600/20"
                  : "bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-700"
              }`}
            >
              <LogIn className="w-4 h-4" />
              <span>Check-in Approvals</span>
              {filteredCheckins.length > 0 ? (
                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-500 text-white animate-pulse">
                  {filteredCheckins.length} pending
                </span>
              ) : (
                <span
                  className={`px-1.5 py-0.5 rounded-full text-[10px] ${
                    activeMainTab === "CHECKINS"
                      ? "bg-white/20 text-white"
                      : "bg-slate-200 dark:bg-slate-700 text-slate-700 dark:text-slate-300"
                  }`}
                >
                  0
                </span>
              )}
            </button>
          )}

          {user && ["SUPER_ADMIN", "ADMIN"].includes(user.role) && (
            <button
              type="button"
              onClick={() => setActiveMainTab("OVERTIME")}
              className={`flex items-center gap-2 px-4 py-2.5 rounded-xl font-bold text-xs transition cursor-pointer ${
                activeMainTab === "OVERTIME"
                  ? "bg-indigo-600 text-white shadow-md shadow-indigo-600/20"
                  : "bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-700"
              }`}
            >
              <Clock className="w-4 h-4" />
              <span>Overtime Approvals</span>
              {filteredOvertime.length > 0 ? (
                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-purple-600 text-white animate-pulse">
                  {filteredOvertime.length} pending
                </span>
              ) : (
                <span
                  className={`px-1.5 py-0.5 rounded-full text-[10px] ${
                    activeMainTab === "OVERTIME"
                      ? "bg-white/20 text-white"
                      : "bg-slate-200 dark:bg-slate-700 text-slate-700 dark:text-slate-300"
                  }`}
                >
                  0
                </span>
              )}
            </button>
          )}

          {user && ["SUPER_ADMIN", "ADMIN"].includes(user.role) && (
            <button
              type="button"
              onClick={() => setActiveMainTab("LEAVES")}
              className={`flex items-center gap-2 px-4 py-2.5 rounded-xl font-bold text-xs transition cursor-pointer ${
                activeMainTab === "LEAVES"
                  ? "bg-indigo-600 text-white shadow-md shadow-indigo-600/20"
                  : "bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-700"
              }`}
            >
              <Calendar className="w-4 h-4" />
              <span>Leave Requests</span>
              {filteredLeaves.length > 0 ? (
                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-600 text-white animate-pulse">
                  {filteredLeaves.length} pending
                </span>
              ) : (
                <span
                  className={`px-1.5 py-0.5 rounded-full text-[10px] ${
                    activeMainTab === "LEAVES"
                      ? "bg-white/20 text-white"
                      : "bg-slate-200 dark:bg-slate-700 text-slate-700 dark:text-slate-300"
                  }`}
                >
                  0
                </span>
              )}
            </button>
          )}
        </div>

        {error && (
          <div className="p-3 text-xs bg-rose-50 text-rose-700 dark:bg-rose-950/60 dark:text-rose-300 border border-rose-200 dark:border-rose-800 rounded-xl flex items-start gap-2">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
            <span className="whitespace-pre-line leading-relaxed">{error}</span>
          </div>
        )}

        {/* Approvals Table Card */}
        {activeMainTab === "TASKS" && (
          <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-xs overflow-hidden">
          {/* Filter Toolbar Section */}
          <div className="p-4 sm:p-5 border-b border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-800/40 space-y-3.5">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="w-8 h-8 rounded-xl bg-amber-100 dark:bg-amber-950/60 text-amber-700 dark:text-amber-400 flex items-center justify-center font-bold text-xs shrink-0 border border-amber-200 dark:border-amber-800">
                  <Filter className="w-4 h-4" />
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="text-sm font-bold text-slate-900 dark:text-white">
                      Filter Approvals Queue
                    </h2>
                    <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-slate-200 dark:bg-slate-700 text-slate-700 dark:text-slate-300">
                      {filteredAndSortedTasks.length} of {tasks.length} {tasks.length === 1 ? "task" : "tasks"}
                    </span>
                  </div>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    Filter by branch, submitter, priority, submission date, or designated approver
                  </p>
                </div>
              </div>

              {hasActiveFilters && (
                <button
                  type="button"
                  onClick={resetAllFilters}
                  className="self-start sm:self-auto inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold text-rose-600 dark:text-rose-400 bg-rose-50 hover:bg-rose-100 dark:bg-rose-950/50 dark:hover:bg-rose-900/60 border border-rose-200 dark:border-rose-900 transition cursor-pointer"
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                  <span>Reset All Filters</span>
                </button>
              )}
            </div>

            {/* Filter Controls Grid */}
            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3 text-xs">
              {/* 1. Branch Filter */}
              <div>
                <label className="block text-[11px] font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300 mb-1 flex items-center gap-1">
                  <Building2 className="w-3.5 h-3.5 text-blue-500" />
                  <span>Branch</span>
                </label>
                <select
                  value={branchFilter}
                  onChange={(e) => handleBranchChange(e.target.value)}
                  className="w-full text-xs font-medium px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500 shadow-2xs cursor-pointer"
                >
                  <option value="" className="bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100">
                    All Branches
                  </option>
                  {availableBranches.map((b) => (
                    <option
                      key={b}
                      value={b}
                      className="bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100"
                    >
                      {b}
                    </option>
                  ))}
                </select>
              </div>

              {/* 2. Submitted By Filter */}
              <div>
                <label className="block text-[11px] font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300 mb-1 flex items-center gap-1">
                  <UserCheck className="w-3.5 h-3.5 text-indigo-500" />
                  <span>Submitted By</span>
                </label>
                <select
                  value={submittedByFilter}
                  onChange={(e) => setSubmittedByFilter(e.target.value)}
                  className="w-full text-xs font-medium px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500 shadow-2xs cursor-pointer"
                >
                  <option value="" className="bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100">
                    {branchFilter ? `All Submitters in ${branchFilter}` : "All Submitters"}
                  </option>
                  {submitterOptions.map((s) => (
                    <option
                      key={s.id}
                      value={s.id}
                      className="bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100"
                    >
                      {s.name} {s.role ? `(${s.role.replace("_", " ")})` : ""} {s.branch ? `[${s.branch}]` : ""}
                    </option>
                  ))}
                </select>
              </div>

              {/* 3. Priority Filter */}
              <div>
                <label className="block text-[11px] font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300 mb-1 flex items-center gap-1">
                  <AlertCircle className="w-3.5 h-3.5 text-amber-500" />
                  <span>Priority</span>
                </label>
                <select
                  value={priorityFilter}
                  onChange={(e) => setPriorityFilter(e.target.value)}
                  className="w-full text-xs font-medium px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500 shadow-2xs cursor-pointer"
                >
                  <option value="" className="bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100">
                    All Priorities
                  </option>
                  <option value="URGENT" className="bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100">
                    Urgent
                  </option>
                  <option value="HIGH" className="bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100">
                    High
                  </option>
                  <option value="MEDIUM" className="bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100">
                    Medium
                  </option>
                  <option value="LOW" className="bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100">
                    Low
                  </option>
                </select>
              </div>

              {/* 4. Submitted Date Filter */}
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="text-[11px] font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300 flex items-center gap-1">
                    <Calendar className="w-3.5 h-3.5 text-emerald-500" />
                    <span>Submitted Date</span>
                  </label>
                  {submittedDateFilter && (
                    <button
                      type="button"
                      onClick={() => {
                        setSubmittedDateFilter("");
                        setActiveDatePreset("");
                      }}
                      className="text-[10px] text-rose-600 dark:text-rose-400 hover:underline cursor-pointer"
                    >
                      Clear
                    </button>
                  )}
                </div>
                <input
                  type="date"
                  value={submittedDateFilter}
                  onChange={(e) => {
                    setSubmittedDateFilter(e.target.value);
                    setActiveDatePreset("");
                  }}
                  className="w-full text-xs font-medium px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500 shadow-2xs cursor-pointer [color-scheme:light] dark:[color-scheme:dark]"
                />
              </div>

              {/* 5. Designated Approver Filter */}
              <div>
                <label className="block text-[11px] font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300 mb-1 flex items-center gap-1">
                  <ShieldAlert className="w-3.5 h-3.5 text-purple-500" />
                  <span>Designated Approver</span>
                </label>
                <select
                  value={approverFilter}
                  onChange={(e) => setApproverFilter(e.target.value)}
                  className="w-full text-xs font-medium px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500 shadow-2xs cursor-pointer"
                >
                  <option value="" className="bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100">
                    {branchFilter ? `All Approvers in ${branchFilter}` : "All Approvers"}
                  </option>
                  {approverOptions.map((a) => (
                    <option
                      key={a.id}
                      value={a.id}
                      className="bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100"
                    >
                      {a.name} {a.role ? `(${a.role.replace("_", " ")})` : ""} {a.branch ? `[${a.branch}]` : ""}
                    </option>
                  ))}
                </select>
              </div>

              {/* 6. Search Bar */}
              <div>
                <label className="block text-[11px] font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300 mb-1 flex items-center gap-1">
                  <Search className="w-3.5 h-3.5 text-slate-400" />
                  <span>Search</span>
                </label>
                <div className="relative">
                  <input
                    type="text"
                    placeholder="Title, description..."
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    className="w-full text-xs pl-3 pr-8 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-indigo-500 shadow-2xs"
                  />
                  {searchQuery && (
                    <button
                      type="button"
                      onClick={() => setSearchQuery("")}
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 cursor-pointer"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
              </div>
            </div>

            {/* Quick Presets & Active Filters Bar */}
            <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-slate-200/60 dark:border-slate-800/80 text-xs">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] font-medium text-slate-400 mr-1">Date Presets:</span>
                <button
                  type="button"
                  onClick={() => {
                    const now = new Date();
                    const pad = (n: number) => String(n).padStart(2, "0");
                    setSubmittedDateFilter(`${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`);
                    setActiveDatePreset("today");
                  }}
                  className={`px-2.5 py-1 rounded-lg text-[11px] font-medium transition cursor-pointer ${
                    activeDatePreset === "today"
                      ? "bg-indigo-600 text-white shadow-xs"
                      : "bg-white hover:bg-slate-100 dark:bg-slate-800 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-300 border border-slate-200 dark:border-slate-700"
                  }`}
                >
                  Today
                </button>
                <button
                  type="button"
                  onClick={() => {
                    const y = new Date(Date.now() - 24 * 60 * 60 * 1000);
                    const pad = (n: number) => String(n).padStart(2, "0");
                    setSubmittedDateFilter(`${y.getFullYear()}-${pad(y.getMonth() + 1)}-${pad(y.getDate())}`);
                    setActiveDatePreset("yesterday");
                  }}
                  className={`px-2.5 py-1 rounded-lg text-[11px] font-medium transition cursor-pointer ${
                    activeDatePreset === "yesterday"
                      ? "bg-indigo-600 text-white shadow-xs"
                      : "bg-white hover:bg-slate-100 dark:bg-slate-800 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-300 border border-slate-200 dark:border-slate-700"
                  }`}
                >
                  Yesterday
                </button>
                {submittedDateFilter && (
                  <button
                    type="button"
                    onClick={() => {
                      setSubmittedDateFilter("");
                      setActiveDatePreset("");
                    }}
                    className="px-2 py-0.5 rounded-lg text-[11px] font-medium text-slate-500 hover:text-slate-800 dark:hover:text-slate-200 transition cursor-pointer"
                  >
                    All Dates
                  </button>
                )}
              </div>

              {hasActiveFilters && (
                <div className="flex items-center gap-1.5 text-[11px] text-slate-500 dark:text-slate-400">
                  <span>Filtered view active</span>
                </div>
              )}
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 dark:bg-slate-800/50 text-slate-500 uppercase tracking-wider text-[11px] border-b border-slate-200 dark:border-slate-800">
                <tr>
                  <th className="px-5 py-3.5">Task Title</th>
                  <th className="px-5 py-3.5">Submitted By (Assignee)</th>
                  <th className="px-5 py-3.5">Priority</th>

                  {/* Sortable: Submission Date */}
                  <th
                    className="px-5 py-3.5 cursor-pointer hover:bg-slate-100 dark:hover:bg-slate-800/80 transition-colors group select-none"
                    onClick={() => handleSortToggle("date")}
                    title="Click to sort by Submission Date"
                  >
                    <div className="flex items-center gap-1.5">
                      <span>Submitted Date</span>
                      {sortBy === "date" ? (
                        sortOrder === "asc" ? (
                          <ArrowUp className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400" />
                        ) : (
                          <ArrowDown className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400" />
                        )
                      ) : (
                        <ArrowUpDown className="w-3.5 h-3.5 text-slate-400 opacity-50 group-hover:opacity-100" />
                      )}
                    </div>
                  </th>

                  {/* Sortable: Due Date */}
                  <th
                    className="px-5 py-3.5 cursor-pointer hover:bg-slate-100 dark:hover:bg-slate-800/80 transition-colors group select-none"
                    onClick={() => handleSortToggle("due_date")}
                    title="Click to sort by Due Date"
                  >
                    <div className="flex items-center gap-1.5">
                      <span>Due Date</span>
                      {sortBy === "due_date" ? (
                        sortOrder === "asc" ? (
                          <ArrowUp className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400" />
                        ) : (
                          <ArrowDown className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400" />
                        )
                      ) : (
                        <ArrowUpDown className="w-3.5 h-3.5 text-slate-400 opacity-50 group-hover:opacity-100" />
                      )}
                    </div>
                  </th>

                  {/* Sortable: Designated Approver */}
                  <th
                    className="px-5 py-3.5 cursor-pointer hover:bg-slate-100 dark:hover:bg-slate-800/80 transition-colors group select-none"
                    onClick={() => handleSortToggle("approver")}
                    title="Click to sort by Designated Approver"
                  >
                    <div className="flex items-center gap-1.5">
                      <span>Designated Approver</span>
                      {sortBy === "approver" ? (
                        sortOrder === "asc" ? (
                          <ArrowUp className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400" />
                        ) : (
                          <ArrowDown className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400" />
                        )
                      ) : (
                        <ArrowUpDown className="w-3.5 h-3.5 text-slate-400 opacity-50 group-hover:opacity-100" />
                      )}
                    </div>
                  </th>

                  <th className="px-5 py-3.5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {loading ? (
                  <tr>
                    <td colSpan={7} className="px-5 py-12 text-center text-slate-400">
                      Loading approvals...
                    </td>
                  </tr>
                ) : filteredAndSortedTasks.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="px-5 py-12 text-center text-slate-400">
                      {hasActiveFilters ? (
                        <div className="space-y-2">
                          <p>No approval requests match your selected filters.</p>
                          <button
                            type="button"
                            onClick={resetAllFilters}
                            className="px-3 py-1.5 text-xs font-semibold rounded-xl bg-indigo-50 dark:bg-indigo-950/60 text-indigo-600 dark:text-indigo-400 hover:underline cursor-pointer"
                          >
                            Reset all filters
                          </button>
                        </div>
                      ) : (
                        "No pending approval requests. All tasks are up to date!"
                      )}
                    </td>
                  </tr>
                ) : (
                  filteredAndSortedTasks.map((t) => (
                    <tr
                      key={t.id}
                      onClick={() => setSelectedDetailId(t.id)}
                      className="hover:bg-slate-50 dark:hover:bg-slate-800/40 cursor-pointer transition-colors"
                    >
                      <td className="px-5 py-3.5 font-medium text-slate-900 dark:text-white">
                        <span className="font-semibold">{t.title}</span>
                      </td>

                      <td className="px-5 py-3.5">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-slate-800 dark:text-slate-200">
                            {t.assigned_to?.full_name || "Unassigned"}
                          </span>
                          {t.assigned_to?.role && <RoleBadge role={t.assigned_to.role} />}
                          {t.assigned_to?.branch && (
                            <span className="text-[10px] px-1.5 py-0.5 rounded-md bg-blue-50 text-blue-700 dark:bg-blue-950/60 dark:text-blue-300 font-medium">
                              {t.assigned_to.branch}
                            </span>
                          )}
                        </div>
                      </td>

                      <td className="px-5 py-3.5">
                        <span
                          className={`font-semibold px-2 py-0.5 rounded-full text-[11px] ${
                            t.priority === "URGENT"
                              ? "bg-rose-100 text-rose-800 dark:bg-rose-950/60 dark:text-rose-300"
                              : t.priority === "HIGH"
                              ? "bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-300"
                              : "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300"
                          }`}
                        >
                          {t.priority}
                        </span>
                      </td>

                      {/* Submitted Date */}
                      <td className="px-5 py-3.5 text-slate-600 dark:text-slate-400 font-medium">
                        {t.updated_at
                          ? new Date(t.updated_at).toLocaleDateString([], {
                              month: "short",
                              day: "numeric",
                              year: "numeric",
                            })
                          : t.created_at
                          ? new Date(t.created_at).toLocaleDateString([], {
                              month: "short",
                              day: "numeric",
                              year: "numeric",
                            })
                          : "—"}
                      </td>

                      {/* Due Date */}
                      <td className="px-5 py-3.5 text-slate-600 dark:text-slate-400">
                        {t.due_date ? new Date(t.due_date).toLocaleDateString([], {
                          month: "short",
                          day: "numeric",
                          year: "numeric",
                        }) : "—"}
                      </td>

                      {/* Designated Approver */}
                      <td className="px-5 py-3.5 text-slate-700 dark:text-slate-300">
                        {t.approver ? (
                          <div className="flex items-center gap-2">
                            <div className="w-6 h-6 rounded-full bg-indigo-100 dark:bg-indigo-950 text-indigo-600 dark:text-indigo-400 flex items-center justify-center font-bold text-[11px] shrink-0">
                              {t.approver.full_name?.charAt(0) || "?"}
                            </div>
                            <div className="min-w-0">
                              <span className="font-semibold block leading-tight truncate">
                                {t.approver.full_name}
                              </span>
                              <span className="text-[10px] text-slate-400">
                                {t.approver.role}
                              </span>
                            </div>
                          </div>
                        ) : (
                          <span className="text-slate-400 italic">None</span>
                        )}
                      </td>

                      <td className="px-5 py-3.5 text-right">
                        <div
                          className="flex items-center justify-end gap-2"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <button
                            onClick={() => handleOpenTaskDecision(t, "REJECT")}
                            className="px-2.5 py-1 text-xs font-semibold rounded-lg bg-rose-50 text-rose-700 border border-rose-200 hover:bg-rose-100 dark:bg-rose-950/60 dark:text-rose-300 dark:border-rose-800 flex items-center gap-1 cursor-pointer"
                          >
                            <XCircle className="w-3.5 h-3.5" />
                            <span>Reject</span>
                          </button>
                          <button
                            onClick={() => handleOpenTaskDecision(t, "APPROVE")}
                            className="px-2.5 py-1 text-xs font-semibold rounded-lg bg-emerald-600 text-white hover:bg-emerald-700 flex items-center gap-1 shadow-xs cursor-pointer"
                          >
                            <CheckCircle2 className="w-3.5 h-3.5" />
                            <span>Approve</span>
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
        )}

        {/* Check-in Approvals Queue */}
        {activeMainTab === "CHECKINS" && (
          <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-xs overflow-hidden">
            {/* Header Toolbar */}
            <div className="p-4 sm:p-5 border-b border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-800/40 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="w-8 h-8 rounded-xl bg-amber-100 dark:bg-amber-950/60 text-amber-700 dark:text-amber-400 flex items-center justify-center font-bold text-xs shrink-0 border border-amber-200 dark:border-amber-800">
                  <LogIn className="w-4 h-4" />
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="text-sm font-bold text-slate-900 dark:text-white">
                      Off-Network Check-In Requests
                    </h2>
                    <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-slate-200 dark:bg-slate-700 text-slate-700 dark:text-slate-300">
                      {filteredCheckins.length} of {checkinApprovals.length} pending
                    </span>
                  </div>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    Employees who clicked check-in outside designated office Wi-Fi with GPS location captured
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2 self-start sm:self-auto">
                <div className="flex items-center gap-1.5">
                  <span className="text-[11px] font-bold uppercase tracking-wider text-slate-600 dark:text-slate-300 flex items-center gap-1">
                    <Building2 className="w-3.5 h-3.5 text-blue-500" />
                    <span>Branch:</span>
                  </span>
                  <select
                    value={branchFilter}
                    onChange={(e) => handleBranchChange(e.target.value)}
                    className="text-xs font-medium px-3 py-1.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500 shadow-2xs cursor-pointer"
                  >
                    <option value="" className="bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100">
                      All Branches
                    </option>
                    {availableBranches.map((b) => (
                      <option
                        key={b}
                        value={b}
                        className="bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100"
                      >
                        {b}
                      </option>
                    ))}
                  </select>
                </div>

                <button
                  type="button"
                  onClick={() => loadCheckins()}
                  disabled={loadingCheckins}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-700 transition cursor-pointer"
                >
                  <RotateCcw className={`w-3.5 h-3.5 ${loadingCheckins ? "animate-spin" : ""}`} />
                  <span>Refresh</span>
                </button>
              </div>
            </div>

            {/* Check-ins Table */}
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-800/20 text-slate-500 dark:text-slate-400 font-semibold uppercase tracking-wider text-[11px]">
                    <th className="py-3 px-4">Employee</th>
                    <th className="py-3 px-4">Branch / Dept</th>
                    <th className="py-3 px-4">Punch Time</th>
                    <th className="py-3 px-4">Network / IP</th>
                    <th className="py-3 px-4">GPS Location</th>
                    <th className="py-3 px-4">Note</th>
                    <th className="py-3 px-4 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                  {loadingCheckins ? (
                    <tr>
                      <td colSpan={7} className="py-12 text-center text-slate-400">
                        Loading pending check-in requests...
                      </td>
                    </tr>
                  ) : filteredCheckins.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="py-12 text-center text-slate-400">
                        <CheckCircle2 className="w-8 h-8 text-emerald-500 mx-auto mb-2 opacity-80" />
                        <p className="font-semibold text-slate-700 dark:text-slate-300">
                          {branchFilter ? `No pending requests for branch "${branchFilter}"` : "All caught up!"}
                        </p>
                        <p className="text-[11px] text-slate-400 mt-1">
                          {branchFilter ? (
                            <button
                              type="button"
                              onClick={() => setBranchFilter("")}
                              className="text-indigo-600 dark:text-indigo-400 underline font-semibold"
                            >
                              Show all branches
                            </button>
                          ) : (
                            "No pending check-in requests. All employees are checking in from authorized Wi-Fi networks."
                          )}
                        </p>
                      </td>
                    </tr>
                  ) : (
                    filteredCheckins.map((item) => {
                      const isCheckout = Boolean(item.checkout_requires_approval && item.check_out_time);
                      const punchTime = isCheckout ? item.check_out_time! : item.check_in_time;
                      const punchIp = isCheckout
                        ? item.check_out_ip_address || item.ip_address
                        : item.ip_address;
                      const punchLat = isCheckout
                        ? (item.check_out_latitude ?? item.latitude)
                        : item.latitude;
                      const punchLng = isCheckout
                        ? (item.check_out_longitude ?? item.longitude)
                        : item.longitude;
                      const punchAcc = isCheckout
                        ? (item.check_out_accuracy ?? item.accuracy)
                        : item.accuracy;

                      return (
                      <tr
                        key={item.id}
                        className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40 transition-colors"
                      >
                        <td className="py-3.5 px-4">
                          <div className="flex items-center gap-2.5">
                            <div className="w-8 h-8 rounded-full bg-indigo-100 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 font-bold text-xs flex items-center justify-center shrink-0">
                              {item.user?.full_name?.charAt(0) || "U"}
                            </div>
                            <div>
                              <div className="font-bold text-slate-900 dark:text-white flex items-center gap-1.5">
                                <span>{item.user?.full_name}</span>
                                <span
                                  className={`px-1.5 py-0.5 rounded text-[9px] font-bold uppercase ${
                                    isCheckout
                                      ? "bg-purple-100 text-purple-700 dark:bg-purple-950/60 dark:text-purple-300"
                                      : "bg-blue-100 text-blue-700 dark:bg-blue-950/60 dark:text-blue-300"
                                  }`}
                                >
                                  {isCheckout ? "Check-Out" : "Check-In"}
                                </span>
                              </div>
                              <div className="text-[11px] text-slate-400 truncate max-w-[160px]">
                                {item.user?.email}
                              </div>
                            </div>
                          </div>
                        </td>

                        <td className="py-3.5 px-4 text-[11px]">
                          <div className="font-semibold text-slate-700 dark:text-slate-300">
                            {item.user?.branch || "General Branch"}
                          </div>
                          <div className="text-slate-400">
                            {item.user?.department || "General"}
                          </div>
                        </td>

                        <td className="py-3.5 px-4 text-[11px] font-mono">
                          <div className="font-semibold text-slate-900 dark:text-white">
                            {item.date}
                          </div>
                          <div className="text-slate-400">
                            {punchTime ? new Date(punchTime).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "—"}
                          </div>
                        </td>

                        <td className="py-3.5 px-4">
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[10px] font-bold bg-amber-50 text-amber-800 dark:bg-amber-950/60 dark:text-amber-300 border border-amber-200 dark:border-amber-800">
                            <Wifi className="w-3 h-3 text-amber-600 dark:text-amber-400" />
                            <span>Outside Office Wi-Fi</span>
                          </span>
                          <div className="font-mono text-[10px] text-slate-400 mt-0.5">
                            IP: {punchIp || "Unknown"}
                          </div>
                        </td>

                        <td className="py-3.5 px-4">
                          {punchLat != null && punchLng != null ? (
                            <div className="space-y-1">
                              <div className="font-mono text-[11px] text-slate-700 dark:text-slate-300">
                                {punchLat.toFixed(5)}, {punchLng.toFixed(5)}
                              </div>
                              {punchAcc != null && (
                                <div className="text-[10px] text-slate-400">
                                  Acc: ±{Math.round(punchAcc)}m
                                </div>
                              )}
                              {getGoogleMapsUrl(punchLat, punchLng) && (
                                <a
                                  href={getGoogleMapsUrl(punchLat, punchLng)!}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="inline-flex items-center gap-1 text-[11px] font-bold text-indigo-600 dark:text-indigo-400 hover:underline"
                                >
                                  <MapPin className="w-3 h-3" />
                                  <span>View on Google Maps</span>
                                  <ExternalLink className="w-2.5 h-2.5" />
                                </a>
                              )}
                            </div>
                          ) : (
                            <span className="text-[11px] text-slate-400 italic">
                              GPS not available
                            </span>
                          )}
                        </td>

                        <td className="py-3.5 px-4 text-[11px] text-slate-600 dark:text-slate-400 max-w-xs truncate">
                          {(isCheckout ? item.check_out_note || item.check_in_note : item.check_in_note) || "—"}
                        </td>

                        <td className="py-3.5 px-4 text-right">
                          <div className="flex items-center justify-end gap-1.5">
                            <button
                              type="button"
                              onClick={() => {
                                setActiveCheckin(item);
                                setCheckinDecision("REJECT");
                                setCheckinReason("");
                              }}
                              className="px-2.5 py-1.5 rounded-xl font-bold text-xs bg-rose-50 text-rose-700 hover:bg-rose-100 dark:bg-rose-950/60 dark:text-rose-300 dark:hover:bg-rose-900/60 border border-rose-200 dark:border-rose-800 transition cursor-pointer flex items-center gap-1"
                            >
                              <XCircle className="w-3.5 h-3.5" />
                              <span>Reject</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setActiveCheckin(item);
                                setCheckinDecision("APPROVE");
                                setCheckinReason("");
                              }}
                              className="px-3 py-1.5 rounded-xl font-bold text-xs bg-emerald-600 hover:bg-emerald-700 text-white shadow-xs transition cursor-pointer flex items-center gap-1"
                            >
                              <CheckCircle2 className="w-3.5 h-3.5" />
                              <span>Approve</span>
                            </button>
                          </div>
                        </td>
                      </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* Task Decision Modal */}
        {activeTask && (
          <div className="fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-xs flex items-center justify-center p-3 sm:p-4 overflow-y-auto">
            <div
              className={`bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl w-full shadow-2xl p-5 sm:p-6 space-y-4 my-auto max-h-[90vh] overflow-y-auto ${
                user?.role === "SUPER_ADMIN" && decisionAction === "APPROVE" ? "max-w-2xl" : "max-w-md"
              }`}
            >
              {user?.role === "SUPER_ADMIN" && decisionAction === "APPROVE" ? (
                <>
                  <div className="flex items-start justify-between border-b border-slate-200 dark:border-slate-800 pb-3">
                    <div className="flex items-center gap-2.5">
                      <div className="w-9 h-9 rounded-xl bg-emerald-100 dark:bg-emerald-950/60 text-emerald-600 dark:text-emerald-400 flex items-center justify-center shrink-0">
                        <ShieldAlert className="w-5 h-5" />
                      </div>
                      <div>
                        <h3 className="text-base font-bold text-slate-900 dark:text-white flex items-center gap-2">
                          <span>Super Admin Approval Override</span>
                        </h3>
                        <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                          Review pending tasks for this user and their subordinates before confirming approval.
                        </p>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        setActiveTask(null);
                        setPendingContext(null);
                      }}
                      className="p-1.5 rounded-lg text-slate-400 hover:text-slate-600 hover:bg-slate-100 dark:hover:bg-slate-800 dark:hover:text-slate-200 cursor-pointer"
                    >
                      <X className="w-4 h-4" />
                    </button>
                  </div>

                  <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700/80 text-xs flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <span className="text-slate-400 font-medium">Task: </span>
                      <strong className="text-slate-900 dark:text-white font-semibold">{activeTask.title}</strong>
                    </div>
                    <div className="flex items-center gap-2">
                      {activeTask.priority && (
                        <span
                          className={`px-2 py-0.5 rounded-md text-[10px] font-bold ${
                            activeTask.priority === "URGENT"
                              ? "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300"
                              : activeTask.priority === "HIGH"
                              ? "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                              : "bg-slate-200 text-slate-700 dark:bg-slate-700 dark:text-slate-300"
                          }`}
                        >
                          {activeTask.priority}
                        </span>
                      )}
                      {activeTask.due_date && (
                        <span className="text-slate-500 text-[11px] flex items-center gap-1">
                          <Calendar className="w-3 h-3" />
                          {new Date(activeTask.due_date).toLocaleDateString()}
                        </span>
                      )}
                    </div>
                  </div>

                  {loadingPendingContext && (
                    <div className="py-8 flex flex-col items-center justify-center gap-2 text-slate-500">
                      <Loader2 className="w-6 h-6 animate-spin text-indigo-600" />
                      <p className="text-xs font-medium">Loading hierarchy & pending tasks context...</p>
                    </div>
                  )}

                  {pendingContextError && (
                    <div className="p-3 rounded-xl bg-rose-50 dark:bg-rose-950/60 border border-rose-200 dark:border-rose-800 text-rose-700 dark:text-rose-300 text-xs flex items-start gap-2">
                      <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                      <div className="space-y-1">
                        <p className="font-semibold">Unable to fetch pending context</p>
                        <p className="text-[11px]">{pendingContextError}</p>
                      </div>
                    </div>
                  )}

                  {pendingContext && !loadingPendingContext && (
                    <div className="space-y-4">
                      {/* User Context Info Card */}
                      <div className="p-3 rounded-xl bg-indigo-50/60 dark:bg-indigo-950/30 border border-indigo-200 dark:border-indigo-900/60 text-xs">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <UserCheck className="w-4 h-4 text-indigo-600 dark:text-indigo-400 shrink-0" />
                            <span className="text-slate-500 dark:text-slate-400">
                              {pendingContext.approver ? "Designated Approver:" : "Assigned User:"}
                            </span>
                            <strong className="text-slate-900 dark:text-white font-semibold">
                              {pendingContext.primary_user.full_name}
                            </strong>
                            <RoleBadge role={pendingContext.primary_user.role as Role} />
                            {pendingContext.primary_user.branch && (
                              <span className="text-[10px] px-1.5 py-0.5 rounded bg-blue-100 text-blue-800 dark:bg-blue-900/60 dark:text-blue-300 font-medium">
                                {pendingContext.primary_user.branch}
                              </span>
                            )}
                          </div>
                          {pendingContext.assignee &&
                            pendingContext.approver &&
                            pendingContext.assignee.user_id !== pendingContext.approver.user_id && (
                              <span className="text-[11px] text-slate-500">
                                Assignee:{" "}
                                <strong className="text-slate-700 dark:text-slate-300">
                                  {pendingContext.assignee.full_name}
                                </strong>{" "}
                                ({pendingContext.assignee.role})
                              </span>
                            )}
                        </div>
                      </div>

                      {/* Section 1: Tasks Pending for that user */}
                      <div className="space-y-2">
                        <div className="flex items-center justify-between">
                          <div className="flex items-center gap-2 text-xs font-bold text-slate-800 dark:text-slate-200">
                            <Clock className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400" />
                            <span>Tasks Pending for {pendingContext.primary_user.full_name}</span>
                          </div>
                          <span
                            className={`text-[11px] px-2 py-0.5 rounded-full font-bold ${
                              pendingContext.primary_user.user_pending_tasks.length > 0
                                ? "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                                : "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
                            }`}
                          >
                            {pendingContext.primary_user.user_pending_tasks.length} pending
                          </span>
                        </div>

                        {pendingContext.primary_user.user_pending_tasks.length === 0 ? (
                          <div className="p-2.5 rounded-lg bg-emerald-50 dark:bg-emerald-950/30 border border-emerald-200 dark:border-emerald-800/50 text-xs text-emerald-700 dark:text-emerald-300 flex items-center gap-2">
                            <Check className="w-4 h-4 text-emerald-600 shrink-0" />
                            <span>No pending tasks for this user.</span>
                          </div>
                        ) : (
                          <div className="max-h-36 overflow-y-auto space-y-1.5 border border-slate-200 dark:border-slate-800 rounded-xl p-2.5 bg-slate-50/50 dark:bg-slate-900/40 divide-y divide-slate-100 dark:divide-slate-800">
                            {pendingContext.primary_user.user_pending_tasks.map((item) => (
                              <div
                                key={item.id}
                                className="pt-1.5 first:pt-0 flex items-center justify-between text-xs gap-2"
                              >
                                <div className="truncate flex-1 min-w-0">
                                  <span className="font-semibold text-slate-800 dark:text-slate-200 truncate block">
                                    {item.title}
                                  </span>
                                  <div className="flex items-center gap-1.5 text-[10px] text-slate-500 mt-0.5">
                                    <span className="capitalize">
                                      {item.status.toLowerCase().replace(/_/g, " ")}
                                    </span>
                                    {item.due_date && (
                                      <>
                                        <span>•</span>
                                        <span>Due: {new Date(item.due_date).toLocaleDateString()}</span>
                                      </>
                                    )}
                                  </div>
                                </div>
                                <div className="flex items-center gap-1.5 shrink-0">
                                  {item.is_overdue && (
                                    <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-rose-100 text-rose-700 dark:bg-rose-950 dark:text-rose-300">
                                      Overdue
                                    </span>
                                  )}
                                  {item.is_due_today && (
                                    <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-amber-100 text-amber-700 dark:bg-amber-950 dark:text-amber-300">
                                      Due Today
                                    </span>
                                  )}
                                  <span
                                    className={`text-[10px] font-semibold px-1.5 py-0.5 rounded ${
                                      item.priority === "URGENT" || item.priority === "HIGH"
                                        ? "bg-rose-50 text-rose-700 dark:bg-rose-950/60 dark:text-rose-300"
                                        : "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300"
                                    }`}
                                  >
                                    {item.priority}
                                  </span>
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>

                      {/* Section 2: Tasks Pending for subordinates */}
                      <div className="space-y-2">
                        <div className="flex items-center justify-between pt-1">
                          <div className="flex items-center gap-2 text-xs font-bold text-slate-800 dark:text-slate-200">
                            <Users className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400" />
                            <span>
                              Tasks Pending for Users Under Him ({pendingContext.primary_user.subordinates_count}{" "}
                              subordinates)
                            </span>
                          </div>
                          <span
                            className={`text-[11px] px-2 py-0.5 rounded-full font-bold ${
                              pendingContext.primary_user.subordinates_pending_tasks.length > 0
                                ? "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                                : "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
                            }`}
                          >
                            {pendingContext.primary_user.subordinates_pending_tasks.length} pending
                          </span>
                        </div>

                        {pendingContext.primary_user.subordinates_count === 0 ? (
                          <div className="p-2.5 rounded-lg bg-slate-50 dark:bg-slate-800/40 border border-slate-200 dark:border-slate-800 text-xs text-slate-500 dark:text-slate-400">
                            No subordinate employees report directly or indirectly under this user.
                          </div>
                        ) : pendingContext.primary_user.subordinates_pending_tasks.length === 0 ? (
                          <div className="p-2.5 rounded-lg bg-emerald-50 dark:bg-emerald-950/30 border border-emerald-200 dark:border-emerald-800/50 text-xs text-emerald-700 dark:text-emerald-300 flex items-center gap-2">
                            <Check className="w-4 h-4 text-emerald-600 shrink-0" />
                            <span>All subordinate tasks are completed.</span>
                          </div>
                        ) : (
                          <div className="max-h-44 overflow-y-auto space-y-2 border border-slate-200 dark:border-slate-800 rounded-xl p-2.5 bg-slate-50/50 dark:bg-slate-900/40 divide-y divide-slate-100 dark:divide-slate-800">
                            {pendingContext.primary_user.subordinates_pending_tasks.map((subTask) => (
                              <div
                                key={subTask.id}
                                className="pt-2 first:pt-0 flex items-start justify-between text-xs gap-2"
                              >
                                <div className="truncate flex-1 min-w-0">
                                  <div className="flex items-center gap-1.5">
                                    <span className="font-semibold text-slate-900 dark:text-white truncate">
                                      {subTask.assigned_to_name}
                                    </span>
                                    <RoleBadge role={subTask.assigned_to_role as Role} />
                                  </div>
                                  <p className="text-slate-700 dark:text-slate-300 text-xs font-medium truncate mt-0.5">
                                    {subTask.title}
                                  </p>
                                  <div className="flex items-center gap-1.5 text-[10px] text-slate-500 mt-0.5">
                                    <span className="capitalize">
                                      {subTask.status.toLowerCase().replace(/_/g, " ")}
                                    </span>
                                    {subTask.due_date && (
                                      <>
                                        <span>•</span>
                                        <span>Due: {new Date(subTask.due_date).toLocaleDateString()}</span>
                                      </>
                                    )}
                                  </div>
                                </div>
                                <div className="flex items-center gap-1.5 shrink-0 pt-0.5">
                                  {subTask.is_overdue && (
                                    <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-rose-100 text-rose-700 dark:bg-rose-950 dark:text-rose-300">
                                      Overdue
                                    </span>
                                  )}
                                  {subTask.is_due_today && (
                                    <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-amber-100 text-amber-700 dark:bg-amber-950 dark:text-amber-300">
                                      Due Today
                                    </span>
                                  )}
                                  <span
                                    className={`text-[10px] font-semibold px-1.5 py-0.5 rounded ${
                                      subTask.priority === "URGENT" || subTask.priority === "HIGH"
                                        ? "bg-rose-50 text-rose-700 dark:bg-rose-950/60 dark:text-rose-300"
                                        : "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300"
                                    }`}
                                  >
                                    {subTask.priority}
                                  </span>
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>

                      {/* Notice / Confirmation Banner */}
                      {pendingContext.total_pending_count > 0 ? (
                        <div className="p-3 rounded-xl bg-amber-50 dark:bg-amber-950/50 border border-amber-300 dark:border-amber-800 text-amber-900 dark:text-amber-200 text-xs flex items-start gap-2.5">
                          <AlertCircle className="w-4 h-4 text-amber-600 dark:text-amber-400 shrink-0 mt-0.5" />
                          <div>
                            <p className="font-semibold">Super Admin Override Notice</p>
                            <p className="text-[11px] mt-0.5 leading-relaxed">
                              There are {pendingContext.total_pending_count} pending task(s) remaining for this user
                              and their subordinates. Confirming will approve and close this task, overriding standard
                              subordinate task completion requirements.
                            </p>
                          </div>
                        </div>
                      ) : (
                        <div className="p-3 rounded-xl bg-emerald-50 dark:bg-emerald-950/50 border border-emerald-300 dark:border-emerald-800 text-emerald-900 dark:text-emerald-200 text-xs flex items-center gap-2.5">
                          <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
                          <span>All tasks for this user and subordinates are completed. Safe to approve.</span>
                        </div>
                      )}
                    </div>
                  )}

                  <div>
                    <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 uppercase mb-1">
                      Review Feedback / Comments (Optional)
                    </label>
                    <textarea
                      rows={2}
                      value={decisionNotes}
                      onChange={(e) => setDecisionNotes(e.target.value)}
                      placeholder="Optional approval note or praise..."
                      className="w-full px-3.5 py-2 text-xs rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                  </div>

                  <div className="flex justify-end gap-2 pt-2 border-t border-slate-200 dark:border-slate-800">
                    <button
                      type="button"
                      onClick={() => {
                        setActiveTask(null);
                        setPendingContext(null);
                      }}
                      className="px-4 py-2 text-xs font-medium rounded-xl border border-slate-300 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800 cursor-pointer"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      onClick={handleDecisionSubmit}
                      disabled={submitting || loadingPendingContext}
                      className="px-5 py-2 text-xs font-semibold rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white shadow-md flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
                    >
                      <CheckCircle2 className="w-4 h-4" />
                      <span>
                        {submitting
                          ? "Processing..."
                          : pendingContext?.total_pending_count && pendingContext.total_pending_count > 0
                          ? "Confirm & Override Approval"
                          : "Confirm & Approve Task"}
                      </span>
                    </button>
                  </div>
                </>
              ) : (
                <>
                  <h3 className="text-sm sm:text-base font-bold text-slate-900 dark:text-white flex items-center gap-2">
                    {decisionAction === "APPROVE" ? (
                      <>
                        <CheckCircle2 className="w-5 h-5 text-emerald-600" />
                        <span>Approve & Close Task</span>
                      </>
                    ) : (
                      <>
                        <XCircle className="w-5 h-5 text-rose-600" />
                        <span>Reject Task (Return to In Progress)</span>
                      </>
                    )}
                  </h3>
                  <p className="text-xs text-slate-600 dark:text-slate-400">
                    Task: <strong className="text-slate-900 dark:text-white">{activeTask.title}</strong>
                  </p>

                  <div>
                    <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 uppercase mb-1">
                      Review Feedback / Comments
                    </label>
                    <textarea
                      rows={3}
                      value={decisionNotes}
                      onChange={(e) => setDecisionNotes(e.target.value)}
                      placeholder={
                        decisionAction === "APPROVE"
                          ? "Optional praise or completion note..."
                          : "Explain what revisions or changes are required before this task can be approved..."
                      }
                      className="w-full px-3.5 py-2 text-xs rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                  </div>

                  <div className="flex justify-end gap-2 pt-2">
                    <button
                      type="button"
                      onClick={() => {
                        setActiveTask(null);
                        setPendingContext(null);
                      }}
                      className="px-4 py-2 text-xs font-medium rounded-xl border border-slate-300 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800 cursor-pointer"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      onClick={handleDecisionSubmit}
                      disabled={submitting}
                      className={`px-5 py-2 text-xs font-semibold rounded-xl text-white shadow-md cursor-pointer ${
                        decisionAction === "APPROVE"
                          ? "bg-emerald-600 hover:bg-emerald-700"
                          : "bg-rose-600 hover:bg-rose-700"
                      }`}
                    >
                      {submitting ? "Processing..." : `Confirm ${decisionAction}`}
                    </button>
                  </div>
                </>
              )}
            </div>
          </div>
        )}

        {/* Overtime Approvals Table */}
        {activeMainTab === "OVERTIME" && user && ["SUPER_ADMIN", "ADMIN"].includes(user.role) && (
          <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-xs overflow-hidden">
            <div className="p-4 sm:p-5 border-b border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-800/40 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="w-8 h-8 rounded-xl bg-purple-100 dark:bg-purple-950/60 text-purple-700 dark:text-purple-400 flex items-center justify-center font-bold text-xs shrink-0 border border-purple-200 dark:border-purple-800">
                  <Clock className="w-4 h-4" />
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="text-sm font-bold text-slate-900 dark:text-white">
                      Overtime &amp; Missed Check-Out Approvals
                    </h2>
                    <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-purple-100 dark:bg-purple-950 text-purple-700 dark:text-purple-300">
                      {filteredOvertime.length} of {overtimeApprovals.length} pending
                    </span>
                  </div>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    Employees who passed their scheduled checkout time. Approve to count extra hours as overtime, or reject to close on scheduled time.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => loadOvertime()}
                disabled={loadingOvertime}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-700 transition cursor-pointer self-start sm:self-auto"
              >
                <RotateCcw className={`w-3.5 h-3.5 ${loadingOvertime ? "animate-spin" : ""}`} />
                <span>Refresh</span>
              </button>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-800/20 text-slate-500 dark:text-slate-400 font-semibold uppercase tracking-wider text-[11px]">
                    <th className="py-3 px-4">Employee</th>
                    <th className="py-3 px-4">Branch / Dept</th>
                    <th className="py-3 px-4">Date &amp; Shift</th>
                    <th className="py-3 px-4">Check-In / Out</th>
                    <th className="py-3 px-4 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                  {loadingOvertime ? (
                    <tr>
                      <td colSpan={5} className="py-12 text-center text-slate-400">
                        Loading pending overtime requests...
                      </td>
                    </tr>
                  ) : filteredOvertime.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="py-12 text-center text-slate-400">
                        <CheckCircle2 className="w-8 h-8 text-emerald-500 mx-auto mb-2 opacity-80" />
                        <p className="font-semibold text-slate-700 dark:text-slate-300">All caught up!</p>
                        <p className="text-[11px] text-slate-400 mt-1">
                          No pending overtime or missed check-out requests.
                        </p>
                      </td>
                    </tr>
                  ) : (
                    filteredOvertime.map((item) => (
                      <tr key={item.id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40 transition-colors">
                        <td className="py-3.5 px-4">
                          <div className="font-bold text-slate-900 dark:text-white">{item.user?.full_name}</div>
                          <div className="text-[11px] text-slate-400">{item.user?.email}</div>
                        </td>
                        <td className="py-3.5 px-4 text-[11px]">
                          <div className="font-semibold text-slate-700 dark:text-slate-300">
                            {item.user?.branch || "General Branch"}
                          </div>
                          <div className="text-slate-400">{item.user?.department || "General"}</div>
                        </td>
                        <td className="py-3.5 px-4 text-[11px] font-mono">
                          <div className="font-semibold text-slate-900 dark:text-white">{item.date}</div>
                          <div className="text-slate-400">
                            Sched Out: {item.schedule_check_out || "—"}
                          </div>
                        </td>
                        <td className="py-3.5 px-4 text-[11px] font-mono">
                          <div>
                            In: {item.check_in_time ? new Date(item.check_in_time).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "—"}
                          </div>
                          <div className={item.check_out_time ? "text-slate-600 dark:text-slate-300" : "text-amber-600 dark:text-amber-400 font-semibold"}>
                            Out: {item.check_out_time
                              ? new Date(item.check_out_time).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
                              : "Still Checked In"}
                          </div>
                        </td>
                        <td className="py-3.5 px-4 text-right">
                          <div className="flex items-center justify-end gap-1.5">
                            <button
                              type="button"
                              onClick={() => {
                                setActiveOvertime(item);
                                setOvertimeDecision("REJECT");
                                setOvertimeReason("");
                              }}
                              className="px-2.5 py-1.5 rounded-xl font-bold text-xs bg-rose-50 text-rose-700 hover:bg-rose-100 dark:bg-rose-950/60 dark:text-rose-300 dark:hover:bg-rose-900/60 border border-rose-200 dark:border-rose-800 transition cursor-pointer flex items-center gap-1"
                            >
                              <XCircle className="w-3.5 h-3.5" />
                              <span>Reject</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setActiveOvertime(item);
                                setOvertimeDecision("APPROVE");
                                setOvertimeReason("");
                              }}
                              className="px-3 py-1.5 rounded-xl font-bold text-xs bg-emerald-600 hover:bg-emerald-700 text-white shadow-xs transition cursor-pointer flex items-center gap-1"
                            >
                              <CheckCircle2 className="w-3.5 h-3.5" />
                              <span>Approve Overtime</span>
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* Overtime Decision Modal */}
        {activeOvertime && (
          <div className="fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-xs flex items-center justify-center p-3 sm:p-4 overflow-y-auto">
            <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl w-full max-w-md shadow-2xl p-5 sm:p-6 space-y-4 my-auto">
              <h3 className="text-sm sm:text-base font-bold text-slate-900 dark:text-white flex items-center gap-2">
                {overtimeDecision === "APPROVE" ? (
                  <>
                    <CheckCircle2 className="w-5 h-5 text-emerald-600" />
                    <span>Approve Overtime Request</span>
                  </>
                ) : (
                  <>
                    <XCircle className="w-5 h-5 text-rose-600" />
                    <span>Reject Overtime &amp; Close On-Time</span>
                  </>
                )}
              </h3>
              <p className="text-xs text-slate-600 dark:text-slate-400">
                Employee: <strong className="text-slate-900 dark:text-white">{activeOvertime.user?.full_name}</strong> ({activeOvertime.date})
              </p>
              <p className="text-[11px] text-slate-500 dark:text-slate-400">
                {overtimeDecision === "APPROVE"
                  ? "Time worked from scheduled checkout until the employee checks out (before 12:00 AM) will be recorded as overtime."
                  : "The employee will be marked as checked out at their scheduled checkout time with 0 overtime."}
              </p>
              {overtimeDecision === "REJECT" && (
                <div>
                  <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 uppercase mb-1">
                    Rejection Reason
                  </label>
                  <textarea
                    rows={3}
                    value={overtimeReason}
                    onChange={(e) => setOvertimeReason(e.target.value)}
                    placeholder="e.g. Overtime was not pre-authorized..."
                    className="w-full px-3.5 py-2 text-xs rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-indigo-500"
                  />
                </div>
              )}
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setActiveOvertime(null)}
                  className="px-4 py-2 text-xs font-medium rounded-xl border border-slate-300 text-slate-600 hover:bg-slate-100"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={handleOvertimeDecisionSubmit}
                  disabled={overtimeSubmitting}
                  className={`px-5 py-2 text-xs font-semibold rounded-xl text-white shadow-md ${
                    overtimeDecision === "APPROVE"
                      ? "bg-emerald-600 hover:bg-emerald-700"
                      : "bg-rose-600 hover:bg-rose-700"
                  }`}
                >
                  {overtimeSubmitting ? "Processing..." : `Confirm ${overtimeDecision}`}
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Leave Requests Table */}
        {activeMainTab === "LEAVES" && user && ["SUPER_ADMIN", "ADMIN"].includes(user.role) && (
          <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-xs overflow-hidden">
            <div className="p-4 sm:p-5 border-b border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-800/40 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="w-8 h-8 rounded-xl bg-amber-100 dark:bg-amber-950/60 text-amber-700 dark:text-amber-400 flex items-center justify-center font-bold text-xs shrink-0 border border-amber-200 dark:border-amber-800">
                  <Calendar className="w-4 h-4" />
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="text-sm font-bold text-slate-900 dark:text-white">
                      Employee Leave Requests
                    </h2>
                    <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-amber-100 dark:bg-amber-950 text-amber-700 dark:text-amber-300">
                      {filteredLeaves.length} of {leaveRequests.length} pending
                    </span>
                  </div>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    Leave requests submitted by employees for specific dates.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => loadLeaveRequests()}
                disabled={loadingLeaves}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-700 transition cursor-pointer self-start sm:self-auto"
              >
                <RotateCcw className={`w-3.5 h-3.5 ${loadingLeaves ? "animate-spin" : ""}`} />
                <span>Refresh</span>
              </button>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-800/20 text-slate-500 dark:text-slate-400 font-semibold uppercase tracking-wider text-[11px]">
                    <th className="py-3 px-4">Employee</th>
                    <th className="py-3 px-4">Branch / Dept</th>
                    <th className="py-3 px-4">Leave Date</th>
                    <th className="py-3 px-4">Description</th>
                    <th className="py-3 px-4 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                  {loadingLeaves ? (
                    <tr>
                      <td colSpan={5} className="py-12 text-center text-slate-400">
                        Loading pending leave requests...
                      </td>
                    </tr>
                  ) : filteredLeaves.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="py-12 text-center text-slate-400">
                        <CheckCircle2 className="w-8 h-8 text-emerald-500 mx-auto mb-2 opacity-80" />
                        <p className="font-semibold text-slate-700 dark:text-slate-300">All caught up!</p>
                        <p className="text-[11px] text-slate-400 mt-1">No pending leave requests.</p>
                      </td>
                    </tr>
                  ) : (
                    filteredLeaves.map((item) => (
                      <tr key={item.id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40 transition-colors">
                        <td className="py-3.5 px-4">
                          <div className="font-bold text-slate-900 dark:text-white flex items-center gap-1.5">
                            <span>{item.user?.full_name}</span>
                            {item.is_paid_leave && (
                              <span className="px-1.5 py-0.5 rounded text-[9px] font-bold bg-emerald-100 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300">
                                Paid Leave
                              </span>
                            )}
                          </div>
                          <div className="text-[11px] text-slate-400">{item.user?.email}</div>
                        </td>
                        <td className="py-3.5 px-4 text-[11px]">
                          <div className="font-semibold text-slate-700 dark:text-slate-300">
                            {item.user?.branch || "General Branch"}
                          </div>
                          <div className="text-slate-400">{item.user?.department || "General"}</div>
                        </td>
                        <td className="py-3.5 px-4 font-mono font-semibold text-slate-900 dark:text-white">
                          {item.leave_date}
                        </td>
                        <td className="py-3.5 px-4 text-slate-600 dark:text-slate-300 max-w-xs">
                          {item.description}
                        </td>
                        <td className="py-3.5 px-4 text-right">
                          <div className="flex items-center justify-end gap-1.5">
                            <button
                              type="button"
                              onClick={() => {
                                setActiveLeaveReq(item);
                                setLeaveReqDecision("REJECT");
                                setLeaveReqReason("");
                              }}
                              className="px-2.5 py-1.5 rounded-xl font-bold text-xs bg-rose-50 text-rose-700 hover:bg-rose-100 dark:bg-rose-950/60 dark:text-rose-300 border border-rose-200 dark:border-rose-800 transition cursor-pointer flex items-center gap-1"
                            >
                              <XCircle className="w-3.5 h-3.5" />
                              <span>Reject</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setActiveLeaveReq(item);
                                setLeaveReqDecision("APPROVE");
                                setLeaveReqReason("");
                              }}
                              className="px-3 py-1.5 rounded-xl font-bold text-xs bg-emerald-600 hover:bg-emerald-700 text-white shadow-xs transition cursor-pointer flex items-center gap-1"
                            >
                              <CheckCircle2 className="w-3.5 h-3.5" />
                              <span>Approve</span>
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* Leave Request Decision Modal */}
        {activeLeaveReq && (
          <div className="fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-xs flex items-center justify-center p-3 sm:p-4">
            <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl w-full max-w-md shadow-2xl p-5 sm:p-6 space-y-4">
              <h3 className="text-sm sm:text-base font-bold text-slate-900 dark:text-white flex items-center gap-2">
                {leaveReqDecision === "APPROVE" ? (
                  <>
                    <CheckCircle2 className="w-5 h-5 text-emerald-600" />
                    <span>Approve Leave Request</span>
                  </>
                ) : (
                  <>
                    <XCircle className="w-5 h-5 text-rose-600" />
                    <span>Reject Leave Request</span>
                  </>
                )}
              </h3>
              <p className="text-xs text-slate-600 dark:text-slate-400">
                Employee: <strong className="text-slate-900 dark:text-white">{activeLeaveReq.user?.full_name}</strong> ({activeLeaveReq.leave_date})
              </p>
              <p className="text-xs text-slate-600 dark:text-slate-300 bg-slate-50 dark:bg-slate-800/60 p-2.5 rounded-xl border border-slate-200 dark:border-slate-700">
                {activeLeaveReq.description}
              </p>
              {leaveReqDecision === "REJECT" && (
                <div>
                  <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 uppercase mb-1">
                    Rejection Reason
                  </label>
                  <textarea
                    rows={3}
                    value={leaveReqReason}
                    onChange={(e) => setLeaveReqReason(e.target.value)}
                    placeholder="Enter reason for rejection..."
                    className="w-full px-3.5 py-2 text-xs rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white"
                  />
                </div>
              )}
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setActiveLeaveReq(null)}
                  className="px-4 py-2 text-xs font-medium rounded-xl border border-slate-300 text-slate-600 hover:bg-slate-100"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={handleLeaveReqDecisionSubmit}
                  disabled={leaveReqSubmitting}
                  className={`px-5 py-2 text-xs font-semibold rounded-xl text-white shadow-md ${
                    leaveReqDecision === "APPROVE"
                      ? "bg-emerald-600 hover:bg-emerald-700"
                      : "bg-rose-600 hover:bg-rose-700"
                  }`}
                >
                  {leaveReqSubmitting ? "Processing..." : `Confirm ${leaveReqDecision}`}
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Check-in Decision Modal */}
        {activeCheckin && (
          <div className="fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-xs flex items-center justify-center p-3 sm:p-4 overflow-y-auto">
            <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl w-full max-w-md shadow-2xl p-5 sm:p-6 space-y-4 my-auto max-h-[90vh] overflow-y-auto">
              <h3 className="text-sm sm:text-base font-bold text-slate-900 dark:text-white flex items-center gap-2">
                {checkinDecision === "APPROVE" ? (
                  <>
                    <CheckCircle2 className="w-5 h-5 text-emerald-600" />
                    <span>Approve Off-Network Check-In</span>
                  </>
                ) : (
                  <>
                    <XCircle className="w-5 h-5 text-rose-600" />
                    <span>Reject Check-In Request</span>
                  </>
                )}
              </h3>
              <p className="text-xs text-slate-600 dark:text-slate-400">
                Employee: <strong className="text-slate-900 dark:text-white">{activeCheckin.user?.full_name}</strong> ({activeCheckin.date})
              </p>

              {activeCheckin.latitude != null && activeCheckin.longitude != null && (
                <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 text-xs flex items-center justify-between">
                  <div className="flex items-center gap-1.5 text-slate-600 dark:text-slate-300 font-mono text-[11px]">
                    <MapPin className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400 shrink-0" />
                    <span>{activeCheckin.latitude.toFixed(5)}, {activeCheckin.longitude.toFixed(5)}</span>
                  </div>
                  {getGoogleMapsUrl(activeCheckin.latitude, activeCheckin.longitude) && (
                    <a
                      href={getGoogleMapsUrl(activeCheckin.latitude, activeCheckin.longitude)!}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="font-bold text-indigo-600 dark:text-indigo-400 hover:underline inline-flex items-center gap-1"
                    >
                      <span>Open Maps</span>
                      <ExternalLink className="w-2.5 h-2.5" />
                    </a>
                  )}
                </div>
              )}

              {checkinDecision === "REJECT" && (
                <div>
                  <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 uppercase mb-1">
                    Rejection Reason
                  </label>
                  <textarea
                    rows={3}
                    value={checkinReason}
                    onChange={(e) => setCheckinReason(e.target.value)}
                    placeholder="e.g. Unverified location, outside service territory..."
                    className="w-full px-3.5 py-2 text-xs rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-indigo-500"
                  />
                </div>
              )}

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setActiveCheckin(null)}
                  className="px-4 py-2 text-xs font-medium rounded-xl border border-slate-300 text-slate-600 hover:bg-slate-100"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={handleCheckinDecisionSubmit}
                  disabled={checkinSubmitting}
                  className={`px-5 py-2 text-xs font-semibold rounded-xl text-white shadow-md ${
                    checkinDecision === "APPROVE"
                      ? "bg-emerald-600 hover:bg-emerald-700"
                      : "bg-rose-600 hover:bg-rose-700"
                  }`}
                >
                  {checkinSubmitting ? "Processing..." : `Confirm ${checkinDecision}`}
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Task Detail Modal */}
        <TaskDetailModal
          taskId={selectedDetailId}
          isOpen={!!selectedDetailId}
          onClose={() => setSelectedDetailId(null)}
          onTaskUpdated={() => {
            loadApprovals();
          }}
        />
      </div>
    </ProtectedRoute>
  );
}


