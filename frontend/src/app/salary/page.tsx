"use client";

import React, { useEffect, useState, useMemo } from "react";
import {
  Banknote,
  Calculator,
  Calendar,
  Clock,
  ChevronLeft,
  ChevronRight,
  TrendingUp,
  AlertCircle,
  CheckCircle2,
  Users,
  Search,
  Filter,
  Layers,
  Building2,
  FileText,
  Plus,
  Pencil,
  Trash2,
  X,
  Sparkles,
  Info,
} from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { salaryApi, salarySchedulesApi, usersApi, getErrorMessage } from "@/lib/api";
import { SalaryCalculation, SalarySchedule, User } from "@/lib/types";
import { ProtectedRoute } from "@/components/ProtectedRoute";
import { RoleBadge } from "@/components/RoleBadge";
import { SalaryScheduleSelector } from "@/components/SalaryScheduleSelector";

export default function SalaryPage() {
  const { user } = useAuth();

  const isSuperAdmin = user?.role === "SUPER_ADMIN";
  const isAdmin = user?.role === "ADMIN";
  const isInCharge = user?.role === "IN_CHARGE";
  const canManageSchedules = isSuperAdmin || isAdmin;
  const canViewTeamSalaries = isSuperAdmin || isAdmin || isInCharge;

  // Tabs: "my_statement" | "schedules" | "team_overview"
  const [activeTab, setActiveTab] = useState<"my_statement" | "schedules" | "team_overview">("my_statement");

  // Selected Month (YYYY-MM)
  const [selectedMonth, setSelectedMonth] = useState<string>("");

  useEffect(() => {
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, "0");
    setSelectedMonth(`${y}-${m}`);
  }, []);

  // My Salary State
  const [mySalary, setMySalary] = useState<SalaryCalculation | null>(null);
  const [loadingMySalary, setLoadingMySalary] = useState<boolean>(false);
  const [mySalaryError, setMySalaryError] = useState<string | null>(null);

  // Schedules List State
  const [schedulesList, setSchedulesList] = useState<SalarySchedule[]>([]);
  const [selectedScheduleId, setSelectedScheduleId] = useState<string | null>(null);
  const [loadingSchedules, setLoadingSchedules] = useState<boolean>(false);

  // Team Overview State
  const [teamSalaries, setTeamSalaries] = useState<SalaryCalculation[]>([]);
  const [loadingTeam, setLoadingTeam] = useState<boolean>(false);
  const [teamSearch, setTeamSearch] = useState<string>("");
  const [inspectUserSalary, setInspectUserSalary] = useState<SalaryCalculation | null>(null);

  // Format month title
  const monthTitle = useMemo(() => {
    if (!selectedMonth) return "Current Month";
    try {
      const [yearStr, monthStr] = selectedMonth.split("-");
      const d = new Date(parseInt(yearStr, 10), parseInt(monthStr, 10) - 1, 1);
      return d.toLocaleDateString("en-US", { month: "long", year: "numeric" });
    } catch {
      return selectedMonth;
    }
  }, [selectedMonth]);

  const handlePrevMonth = () => {
    const [y, m] = selectedMonth.split("-").map(Number);
    const prevDate = new Date(y, m - 2, 1);
    const py = prevDate.getFullYear();
    const pm = String(prevDate.getMonth() + 1).padStart(2, "0");
    setSelectedMonth(`${py}-${pm}`);
  };

  const handleNextMonth = () => {
    const [y, m] = selectedMonth.split("-").map(Number);
    const nextDate = new Date(y, m, 1);
    const ny = nextDate.getFullYear();
    const nm = String(nextDate.getMonth() + 1).padStart(2, "0");
    setSelectedMonth(`${ny}-${nm}`);
  };

  // Fetch My Salary Statement
  const fetchMySalary = async () => {
    setLoadingMySalary(true);
    setMySalaryError(null);
    try {
      const res = await salaryApi.getMySalary(selectedMonth);
      setMySalary(res);
    } catch (err: any) {
      setMySalaryError(getErrorMessage(err, "Failed to load salary statement"));
    } finally {
      setLoadingMySalary(false);
    }
  };

  // Fetch Schedules
  const fetchSchedules = async () => {
    setLoadingSchedules(true);
    try {
      const list = await salarySchedulesApi.list();
      setSchedulesList(list);
      if (list.length > 0 && !selectedScheduleId) {
        setSelectedScheduleId(list[0].id);
      }
    } catch {
      // Handled silently
    } finally {
      setLoadingSchedules(false);
    }
  };

  // Fetch Team Overview
  const fetchTeamOverview = async () => {
    if (!canViewTeamSalaries) return;
    setLoadingTeam(true);
    try {
      const list = await salaryApi.getOverview(selectedMonth);
      setTeamSalaries(list);
    } catch {
      // Handled silently
    } finally {
      setLoadingTeam(false);
    }
  };

  useEffect(() => {
    if (!selectedMonth || !user) return;
    fetchMySalary();
    if (canManageSchedules) {
      fetchSchedules();
    }
    if (canViewTeamSalaries) {
      fetchTeamOverview();
    }
  }, [selectedMonth, user, canManageSchedules, canViewTeamSalaries]);

  // Handle assigning a schedule directly from the overview table
  const handleAssignSchedule = async (userId: string, newScheduleId: string | null) => {
    try {
      await salaryApi.assignUserSchedule(userId, newScheduleId);
      // Refresh team overview and my salary if self
      await fetchTeamOverview();
      if (user?.id === userId) {
        await fetchMySalary();
      }
    } catch (err: any) {
      alert(getErrorMessage(err, "Failed to update employee salary schedule"));
    }
  };

  // Filtered team members
  const filteredTeam = useMemo(() => {
    if (!teamSearch.trim()) return teamSalaries;
    const q = teamSearch.toLowerCase().trim();
    return teamSalaries.filter(
      (item) =>
        item.full_name.toLowerCase().includes(q) ||
        item.email.toLowerCase().includes(q) ||
        (item.department && item.department.toLowerCase().includes(q)) ||
        (item.branch && item.branch.toLowerCase().includes(q)) ||
        item.role.toLowerCase().includes(q)
    );
  }, [teamSalaries, teamSearch]);

  return (
    <ProtectedRoute>
      <div className="space-y-6 pb-12 animate-in fade-in duration-300 max-w-7xl mx-auto">
        {/* Header with Title and Month Controls */}
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 bg-white dark:bg-slate-900 p-5 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs">
          <div>
            <div className="flex items-center gap-2.5">
              <div className="p-2.5 rounded-xl bg-emerald-50 dark:bg-emerald-950/60 text-emerald-600 dark:text-emerald-400">
                <Banknote className="w-6 h-6" />
              </div>
              <div>
                <h1 className="text-xl sm:text-2xl font-bold text-slate-900 dark:text-white flex items-center gap-2">
                  <span>Salary & Compensation</span>
                  <span className="text-xs px-2.5 py-0.5 font-semibold rounded-full bg-emerald-100 dark:bg-emerald-950 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800">
                    Live Rates & Overtime
                  </span>
                </h1>
                <p className="text-xs sm:text-sm text-slate-500 dark:text-slate-400">
                  Monthly earnings, automatic daily/hourly rates, half-day leave calculations, and overtime breakdown.
                </p>
              </div>
            </div>
          </div>

          {/* Month Selector Pill */}
          <div className="flex items-center gap-2 self-start md:self-auto bg-slate-50 dark:bg-slate-800/80 p-1.5 rounded-xl border border-slate-200 dark:border-slate-700 shadow-2xs">
            <button
              onClick={handlePrevMonth}
              className="p-1.5 rounded-lg text-slate-600 dark:text-slate-300 hover:bg-white dark:hover:bg-slate-700 hover:shadow-xs transition-all cursor-pointer"
              title="Previous Month"
            >
              <ChevronLeft className="w-4 h-4" />
            </button>

            <div className="flex items-center gap-2 px-3 py-1">
              <Calendar className="w-4 h-4 text-emerald-600 dark:text-emerald-400" />
              <input
                type="month"
                value={selectedMonth}
                onChange={(e) => e.target.value && setSelectedMonth(e.target.value)}
                className="text-xs font-bold bg-transparent text-slate-900 dark:text-white border-0 focus:outline-none cursor-pointer"
              />
            </div>

            <button
              onClick={handleNextMonth}
              className="p-1.5 rounded-lg text-slate-600 dark:text-slate-300 hover:bg-white dark:hover:bg-slate-700 hover:shadow-xs transition-all cursor-pointer"
              title="Next Month"
            >
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Tab Navigation */}
        <div className="flex items-center gap-2 border-b border-slate-200 dark:border-slate-800 pb-2">
          <button
            onClick={() => setActiveTab("my_statement")}
            className={`px-4 py-2 text-xs sm:text-sm font-semibold rounded-xl transition-all cursor-pointer flex items-center gap-2 ${
              activeTab === "my_statement"
                ? "bg-emerald-600 text-white shadow-sm"
                : "text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
            }`}
          >
            <Banknote className="w-4 h-4" />
            <span>My Salary Statement</span>
          </button>

          {canManageSchedules && (
            <button
              onClick={() => setActiveTab("schedules")}
              className={`px-4 py-2 text-xs sm:text-sm font-semibold rounded-xl transition-all cursor-pointer flex items-center gap-2 ${
                activeTab === "schedules"
                  ? "bg-emerald-600 text-white shadow-sm"
                  : "text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              }`}
            >
              <Calculator className="w-4 h-4" />
              <span>Salary Schedules (CRUD)</span>
            </button>
          )}

          {canViewTeamSalaries && (
            <button
              onClick={() => setActiveTab("team_overview")}
              className={`px-4 py-2 text-xs sm:text-sm font-semibold rounded-xl transition-all cursor-pointer flex items-center gap-2 ${
                activeTab === "team_overview"
                  ? "bg-emerald-600 text-white shadow-sm"
                  : "text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              }`}
            >
              <Users className="w-4 h-4" />
              <span>Staff Salaries Overview</span>
            </button>
          )}
        </div>

        {/* TAB 1: MY SALARY STATEMENT */}
        {activeTab === "my_statement" && (
          <div className="space-y-6">
            {loadingMySalary ? (
              <div className="p-12 text-center text-sm text-slate-500 flex flex-col items-center justify-center gap-3">
                <div className="w-8 h-8 border-3 border-emerald-600 border-t-transparent rounded-full animate-spin" />
                <span>Calculating your {monthTitle} salary statement...</span>
              </div>
            ) : mySalaryError ? (
              <div className="p-4 rounded-xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-800 text-rose-700 dark:text-rose-300 text-sm flex items-center gap-2">
                <AlertCircle className="w-5 h-5 shrink-0" />
                <span>{mySalaryError}</span>
              </div>
            ) : !mySalary || !mySalary.has_salary_schedule ? (
              <div className="p-8 text-center rounded-2xl bg-amber-50 dark:bg-amber-950/20 border border-amber-200 dark:border-amber-800/60 max-w-xl mx-auto space-y-3">
                <div className="w-12 h-12 rounded-full bg-amber-100 dark:bg-amber-900/40 text-amber-600 dark:text-amber-400 flex items-center justify-center mx-auto">
                  <AlertCircle className="w-6 h-6" />
                </div>
                <h3 className="text-base font-bold text-amber-900 dark:text-amber-200">
                  No Salary Schedule Assigned
                </h3>
                <p className="text-xs text-amber-700 dark:text-amber-300">
                  Your account currently does not have an active salary schedule assigned. An Administrator or Super
                  Admin can configure and assign a salary schedule to your profile.
                </p>
              </div>
            ) : (
              <>
                {/* 4 Big Metrics Hero Cards */}
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                  {/* Card 1: Monthly Basic */}
                  <div className="p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xs space-y-2">
                    <div className="flex items-center justify-between text-slate-500 dark:text-slate-400 text-xs font-semibold">
                      <span>Monthly Basic Salary</span>
                      <Banknote className="w-4 h-4 text-emerald-500" />
                    </div>
                    <div className="text-2xl font-black text-slate-900 dark:text-white">
                      ₹{mySalary.monthly_basic_salary.toLocaleString()}
                    </div>
                    <div className="text-[11px] text-slate-500 dark:text-slate-400">
                      Standard {mySalary.monthly_working_days} working days / month
                    </div>
                  </div>

                  {/* Card 2: Shift & Days */}
                  <div className="p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xs space-y-2">
                    <div className="flex items-center justify-between text-slate-500 dark:text-slate-400 text-xs font-semibold">
                      <span>Daily Work Shift</span>
                      <Clock className="w-4 h-4 text-indigo-500" />
                    </div>
                    <div className="text-2xl font-black text-slate-900 dark:text-white">
                      {mySalary.daily_working_hours} <span className="text-sm font-bold text-slate-500">hrs/day</span>
                    </div>
                    <div className="text-[11px] text-slate-500 dark:text-slate-400">
                      Per Day Rate: <span className="font-bold text-slate-700 dark:text-slate-300">₹{mySalary.per_day_salary}</span>
                    </div>
                  </div>

                  {/* Card 3: Overtime Hourly Rate */}
                  <div className="p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xs space-y-2">
                    <div className="flex items-center justify-between text-slate-500 dark:text-slate-400 text-xs font-semibold">
                      <span>Overtime Rate</span>
                      <TrendingUp className="w-4 h-4 text-amber-500" />
                    </div>
                    <div className="text-2xl font-black text-amber-600 dark:text-amber-400">
                      {mySalary.overtime_rate_multiplier}x
                    </div>
                    <div className="text-[11px] text-slate-500 dark:text-slate-400">
                      Pay / OT Hour: <span className="font-bold text-slate-800 dark:text-slate-200">₹{mySalary.overtime_hourly_salary}</span>
                    </div>
                  </div>

                  {/* Card 4: Net Salary Payable (Hero) */}
                  <div className="p-5 rounded-2xl bg-gradient-to-br from-emerald-600 to-teal-700 text-white shadow-md space-y-2">
                    <div className="flex items-center justify-between text-emerald-100 text-xs font-semibold">
                      <span>Net Calculated Salary ({monthTitle})</span>
                      <Sparkles className="w-4 h-4 text-emerald-200" />
                    </div>
                    <div className="text-3xl font-black">
                      ₹{mySalary.net_salary.toLocaleString()}
                    </div>
                    <div className="text-[11px] text-emerald-100 flex items-center justify-between">
                      <span>Earned: ₹{mySalary.earned_basic_salary}</span>
                      <span>OT Pay: +₹{mySalary.overtime_pay}</span>
                    </div>
                  </div>
                </div>

                {/* Detailed Breakdown Grids */}
                <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
                  {/* Left Column: Rate Parameters & Automatic Calculation Example */}
                  <div className="p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xs space-y-4">
                    <div className="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 pb-3">
                      <Calculator className="w-5 h-5 text-emerald-600 dark:text-emerald-400" />
                      <div>
                        <h3 className="font-bold text-slate-900 dark:text-white text-sm">
                          Salary Schedule Formula
                        </h3>
                        <p className="text-[11px] text-slate-500">
                          {mySalary.salary_schedule_name}
                        </p>
                      </div>
                    </div>

                    <div className="space-y-3 text-xs">
                      <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800 space-y-1">
                        <div className="flex justify-between font-medium">
                          <span className="text-slate-500">1. Per Day Working Salary:</span>
                          <span className="font-bold text-slate-900 dark:text-white">₹{mySalary.per_day_salary}</span>
                        </div>
                        <p className="text-[10px] text-slate-400 font-mono">
                          = ₹{mySalary.monthly_basic_salary} ÷ {mySalary.monthly_working_days} days
                        </p>
                      </div>

                      <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800 space-y-1">
                        <div className="flex justify-between font-medium">
                          <span className="text-slate-500">2. Per Hour Working Salary:</span>
                          <span className="font-bold text-slate-900 dark:text-white">₹{mySalary.per_hour_salary}</span>
                        </div>
                        <p className="text-[10px] text-slate-400 font-mono">
                          = ₹{mySalary.per_day_salary} ÷ {mySalary.daily_working_hours} hours
                        </p>
                      </div>

                      <div className="p-3 rounded-xl bg-emerald-50/70 dark:bg-emerald-950/30 border border-emerald-100 dark:border-emerald-900/50 space-y-1">
                        <div className="flex justify-between font-medium">
                          <span className="text-emerald-800 dark:text-emerald-300">3. Overtime Hourly Salary:</span>
                          <span className="font-bold text-emerald-700 dark:text-emerald-300">₹{mySalary.overtime_hourly_salary}</span>
                        </div>
                        <p className="text-[10px] text-emerald-600/80 dark:text-emerald-400/80 font-mono">
                          = {mySalary.overtime_rate_multiplier}x × ₹{mySalary.per_hour_salary}
                        </p>
                      </div>
                    </div>

                    <div className="p-3 rounded-xl bg-blue-50/60 dark:bg-blue-950/20 border border-blue-100 dark:border-blue-900/40 text-[11px] text-blue-700 dark:text-blue-300 space-y-1">
                      <div className="flex items-center gap-1 font-bold">
                        <Info className="w-3.5 h-3.5" />
                        <span>Half-Day Policy Note</span>
                      </div>
                      <p>
                        Half-day leaves are counted as 0.5 day worked, deducting half a day's salary (₹{(mySalary.per_day_salary * 0.5).toFixed(2)}) for that day.
                      </p>
                    </div>
                  </div>

                  {/* Middle Column: Monthly Attendance Stats */}
                  <div className="p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xs space-y-4">
                    <div className="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 pb-3">
                      <Calendar className="w-5 h-5 text-indigo-600 dark:text-indigo-400" />
                      <div>
                        <h3 className="font-bold text-slate-900 dark:text-white text-sm">
                          Attendance & Activity ({monthTitle})
                        </h3>
                        <p className="text-[11px] text-slate-500">
                          Tracked check-ins, leaves, and overtime
                        </p>
                      </div>
                    </div>

                    <div className="space-y-2.5 text-xs">
                      <div className="flex items-center justify-between p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/50">
                        <span className="text-slate-600 dark:text-slate-400">Full Days Present:</span>
                        <span className="font-bold text-slate-900 dark:text-white">
                          {mySalary.present_days} days
                        </span>
                      </div>

                      <div className="flex items-center justify-between p-2.5 rounded-xl bg-amber-50/60 dark:bg-amber-950/20 border border-amber-100 dark:border-amber-900/40">
                        <span className="text-amber-800 dark:text-amber-300">Half-Day Leaves:</span>
                        <span className="font-bold text-amber-700 dark:text-amber-300">
                          {mySalary.half_days} days (0.5x credit)
                        </span>
                      </div>

                      <div className="flex items-center justify-between p-2.5 rounded-xl bg-rose-50/60 dark:bg-rose-950/20 border border-rose-100 dark:border-rose-900/40">
                        <span className="text-rose-800 dark:text-rose-300">Full-Day Leaves:</span>
                        <span className="font-bold text-rose-700 dark:text-rose-300">
                          {mySalary.leave_days} days
                        </span>
                      </div>

                      <div className="flex items-center justify-between p-2.5 rounded-xl bg-emerald-50/60 dark:bg-emerald-950/20 border border-emerald-100 dark:border-emerald-900/40 font-semibold">
                        <span className="text-emerald-800 dark:text-emerald-300">Effective Days Worked:</span>
                        <span className="font-bold text-emerald-700 dark:text-emerald-300">
                          {mySalary.effective_working_days} days
                        </span>
                      </div>

                      <div className="flex items-center justify-between p-2.5 rounded-xl bg-slate-50 dark:bg-slate-800/50">
                        <span className="text-slate-600 dark:text-slate-400">Total Hours Tracked:</span>
                        <span className="font-bold text-slate-900 dark:text-white">
                          {mySalary.total_hours_worked} hrs
                        </span>
                      </div>

                      <div className="flex items-center justify-between p-2.5 rounded-xl bg-indigo-50/60 dark:bg-indigo-950/20 border border-indigo-100 dark:border-indigo-900/40">
                        <span className="text-indigo-800 dark:text-indigo-300">Total Overtime Hours:</span>
                        <span className="font-bold text-indigo-700 dark:text-indigo-300">
                          +{mySalary.total_overtime_hours} hrs
                        </span>
                      </div>
                    </div>
                  </div>

                  {/* Right Column: Monetary Statement Breakdown */}
                  <div className="p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xs space-y-4">
                    <div className="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 pb-3">
                      <FileText className="w-5 h-5 text-emerald-600 dark:text-emerald-400" />
                      <div>
                        <h3 className="font-bold text-slate-900 dark:text-white text-sm">
                          Monthly Pay Statement
                        </h3>
                        <p className="text-[11px] text-slate-500">
                          Summary breakdown for {monthTitle}
                        </p>
                      </div>
                    </div>

                    <div className="space-y-3 text-xs">
                      <div className="flex justify-between items-center pb-2 border-b border-slate-100 dark:border-slate-800">
                        <span className="text-slate-500">Earned Basic Pay:</span>
                        <span className="font-bold text-slate-900 dark:text-white text-sm">
                          ₹{mySalary.earned_basic_salary.toLocaleString()}
                        </span>
                      </div>

                      {mySalary.half_days > 0 && (
                        <div className="flex justify-between items-center pb-2 border-b border-slate-100 dark:border-slate-800 text-amber-600 dark:text-amber-400">
                          <span>Half-Day Deductions ({mySalary.half_days} half days):</span>
                          <span className="font-bold">
                            -₹{mySalary.half_day_deduction.toLocaleString()}
                          </span>
                        </div>
                      )}

                      <div className="flex justify-between items-center pb-2 border-b border-slate-100 dark:border-slate-800 text-indigo-600 dark:text-indigo-400">
                        <span>Overtime Earnings ({mySalary.total_overtime_hours} hrs):</span>
                        <span className="font-bold">
                          +₹{mySalary.overtime_pay.toLocaleString()}
                        </span>
                      </div>

                      <div className="p-3 rounded-xl bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-800 flex justify-between items-center text-sm font-bold text-emerald-900 dark:text-emerald-200">
                        <span>Net Payable Salary:</span>
                        <span className="text-base text-emerald-700 dark:text-emerald-300">
                          ₹{mySalary.net_salary.toLocaleString()}
                        </span>
                      </div>
                    </div>
                  </div>
                </div>
              </>
            )}
          </div>
        )}

        {/* TAB 2: SALARY SCHEDULES & SETUP (CRUD) */}
        {activeTab === "schedules" && canManageSchedules && (
          <div className="space-y-6">
            {/* Interactive Schedule Selector Component */}
            <div className="p-5 rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 shadow-xs space-y-4">
              <div className="border-b border-slate-100 dark:border-slate-800 pb-3">
                <h2 className="text-base font-bold text-slate-900 dark:text-white">
                  Manage Salary Schedules
                </h2>
                <p className="text-xs text-slate-500">
                  Select a schedule to preview details, or use the dropdown controls to create, update, or delete schedules.
                </p>
              </div>

              <SalaryScheduleSelector
                value={selectedScheduleId}
                onChange={(id) => {
                  setSelectedScheduleId(id);
                  fetchSchedules();
                }}
                canManage={true}
                showLiveBreakdown={true}
              />
            </div>

            {/* Complete Schedules Directory Table */}
            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs overflow-hidden">
              <div className="px-5 py-4 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between">
                <div>
                  <h3 className="font-bold text-slate-900 dark:text-white text-sm">
                    Configured Salary Schedules
                  </h3>
                  <p className="text-xs text-slate-500">
                    All defined organizational salary tiers and active rate structures
                  </p>
                </div>
                <span className="px-2.5 py-1 text-xs font-semibold rounded-lg bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300">
                  {schedulesList.length} schedules
                </span>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs border-collapse">
                  <thead>
                    <tr className="bg-slate-50 dark:bg-slate-800/60 border-b border-slate-200 dark:border-slate-800 text-slate-500 uppercase tracking-wider font-semibold">
                      <th className="py-3 px-4">Schedule Name</th>
                      <th className="py-3 px-4">Monthly Basic</th>
                      <th className="py-3 px-4">Working Days</th>
                      <th className="py-3 px-4">Daily Shift</th>
                      <th className="py-3 px-4">Per Day Rate</th>
                      <th className="py-3 px-4">Per Hour Rate</th>
                      <th className="py-3 px-4">OT Multiplier</th>
                      <th className="py-3 px-4">OT Pay / Hr</th>
                      <th className="py-3 px-4 text-center">Assigned Users</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                    {schedulesList.map((sched) => (
                      <tr
                        key={sched.id}
                        className={`hover:bg-slate-50/70 dark:hover:bg-slate-800/40 transition-colors ${
                          selectedScheduleId === sched.id
                            ? "bg-emerald-50/40 dark:bg-emerald-950/20"
                            : ""
                        }`}
                      >
                        <td className="py-3 px-4 font-bold text-slate-900 dark:text-white">
                          {sched.name}
                          {sched.description && (
                            <p className="text-[10px] font-normal text-slate-400">
                              {sched.description}
                            </p>
                          )}
                        </td>
                        <td className="py-3 px-4 font-bold text-slate-800 dark:text-slate-200">
                          ₹{sched.monthly_basic_salary.toLocaleString()}
                        </td>
                        <td className="py-3 px-4 text-slate-600 dark:text-slate-400">
                          {sched.monthly_working_days} d
                        </td>
                        <td className="py-3 px-4 text-slate-600 dark:text-slate-400">
                          {sched.daily_working_hours} h
                        </td>
                        <td className="py-3 px-4 font-bold text-emerald-700 dark:text-emerald-300">
                          ₹{sched.per_day_salary}
                        </td>
                        <td className="py-3 px-4 font-bold text-emerald-700 dark:text-emerald-300">
                          ₹{sched.per_hour_salary}
                        </td>
                        <td className="py-3 px-4 font-bold text-indigo-600 dark:text-indigo-400">
                          {sched.overtime_rate_multiplier}x
                        </td>
                        <td className="py-3 px-4 font-bold text-indigo-700 dark:text-indigo-300">
                          ₹{sched.overtime_hourly_salary}
                        </td>
                        <td className="py-3 px-4 text-center font-bold">
                          <span className="px-2 py-0.5 rounded-full bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300">
                            {sched.assigned_users_count || 0}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}

        {/* TAB 3: STAFF SALARIES OVERVIEW */}
        {activeTab === "team_overview" && canViewTeamSalaries && (
          <div className="space-y-6">
            {/* Search & Summary Bar */}
            <div className="flex flex-col sm:flex-row items-center justify-between gap-4 bg-white dark:bg-slate-900 p-4 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs">
              <div className="relative w-full sm:w-80">
                <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  placeholder="Search staff by name, email, department..."
                  value={teamSearch}
                  onChange={(e) => setTeamSearch(e.target.value)}
                  className="w-full pl-9 pr-4 py-2 text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-emerald-500"
                />
              </div>

              <div className="text-xs text-slate-500 flex items-center gap-3">
                <span>Month: <strong className="text-slate-800 dark:text-slate-200">{monthTitle}</strong></span>
                <span>•</span>
                <span>Total Staff: <strong className="text-slate-800 dark:text-slate-200">{filteredTeam.length}</strong></span>
              </div>
            </div>

            {/* Team Table */}
            <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 shadow-xs overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs border-collapse">
                  <thead>
                    <tr className="bg-slate-50 dark:bg-slate-800/60 border-b border-slate-200 dark:border-slate-800 text-slate-500 uppercase tracking-wider font-semibold">
                      <th className="py-3 px-4">Employee</th>
                      <th className="py-3 px-4">Role & Branch</th>
                      <th className="py-3 px-4">Assigned Salary Schedule</th>
                      <th className="py-3 px-4">Effective Days</th>
                      <th className="py-3 px-4">Overtime</th>
                      <th className="py-3 px-4">Net Salary ({selectedMonth})</th>
                      <th className="py-3 px-4 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                    {loadingTeam ? (
                      <tr>
                        <td colSpan={7} className="py-8 text-center text-slate-500">
                          Loading employee salary details...
                        </td>
                      </tr>
                    ) : filteredTeam.length === 0 ? (
                      <tr>
                        <td colSpan={7} className="py-8 text-center text-slate-500">
                          No staff found matching query.
                        </td>
                      </tr>
                    ) : (
                      filteredTeam.map((calc) => (
                        <tr key={calc.user_id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40 transition-colors">
                          <td className="py-3 px-4">
                            <p className="font-bold text-slate-900 dark:text-white">{calc.full_name}</p>
                            <p className="text-[11px] text-slate-400">{calc.email}</p>
                          </td>
                          <td className="py-3 px-4">
                            <div className="flex flex-col gap-1 items-start">
                              <RoleBadge role={calc.role as any} />
                              <span className="text-[10px] text-slate-500">
                                {calc.branch || "No Branch"} • {calc.department || "No Dept"}
                              </span>
                            </div>
                          </td>
                          <td className="py-3 px-4">
                            {canManageSchedules ? (
                              <select
                                value={calc.salary_schedule_id || ""}
                                onChange={(e) => handleAssignSchedule(calc.user_id, e.target.value || null)}
                                className="px-2.5 py-1 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white focus:outline-none focus:ring-1 focus:ring-emerald-500 cursor-pointer"
                              >
                                <option value="">-- No Schedule Assigned --</option>
                                {schedulesList.map((s) => (
                                  <option key={s.id} value={s.id}>
                                    {s.name} (₹{s.monthly_basic_salary})
                                  </option>
                                ))}
                              </select>
                            ) : (
                              <span className="font-semibold text-slate-700 dark:text-slate-300">
                                {calc.salary_schedule_name || "None"}
                              </span>
                            )}
                          </td>
                          <td className="py-3 px-4">
                            <span className="font-bold text-slate-800 dark:text-slate-200">
                              {calc.effective_working_days} d
                            </span>
                            {calc.half_days > 0 && (
                              <span className="text-[10px] text-amber-600 block">
                                ({calc.half_days} half days)
                              </span>
                            )}
                          </td>
                          <td className="py-3 px-4">
                            <span className="font-bold text-indigo-600 dark:text-indigo-400">
                              {calc.total_overtime_hours > 0 ? `+${calc.total_overtime_hours} hrs` : "0 hrs"}
                            </span>
                          </td>
                          <td className="py-3 px-4">
                            {calc.has_salary_schedule ? (
                              <div>
                                <span className="font-black text-emerald-700 dark:text-emerald-300 text-sm">
                                  ₹{calc.net_salary.toLocaleString()}
                                </span>
                                <span className="text-[10px] text-slate-400 block">
                                  Basic: ₹{calc.earned_basic_salary}
                                </span>
                              </div>
                            ) : (
                              <span className="text-[11px] text-slate-400 italic">Not Assigned</span>
                            )}
                          </td>
                          <td className="py-3 px-4 text-right">
                            <button
                              onClick={() => setInspectUserSalary(calc)}
                              className="px-3 py-1 text-xs font-semibold rounded-lg bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-100 border border-emerald-200 dark:border-emerald-800 transition-colors cursor-pointer"
                            >
                              Statement
                            </button>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}

        {/* Detailed Statement Modal for Inspecting an Employee */}
        {inspectUserSalary && (
          <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/60 backdrop-blur-xs animate-in fade-in">
            <div className="w-full max-w-2xl bg-white dark:bg-slate-900 rounded-2xl shadow-2xl border border-slate-200 dark:border-slate-800 overflow-hidden flex flex-col max-h-[90vh]">
              <div className="px-5 py-4 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <div className="p-2 rounded-xl bg-emerald-100 dark:bg-emerald-950/60 text-emerald-600 dark:text-emerald-400">
                    <FileText className="w-5 h-5" />
                  </div>
                  <div>
                    <h3 className="text-base font-bold text-slate-900 dark:text-white">
                      Salary Statement: {inspectUserSalary.full_name}
                    </h3>
                    <p className="text-xs text-slate-500">
                      {inspectUserSalary.email} • {inspectUserSalary.branch || "Branch"} • {inspectUserSalary.department || "Dept"} ({monthTitle})
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setInspectUserSalary(null)}
                  className="p-1.5 rounded-lg text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 cursor-pointer"
                >
                  <X className="w-5 h-5" />
                </button>
              </div>

              <div className="p-5 overflow-y-auto space-y-4 text-xs">
                {/* 3 Metric Summary */}
                <div className="grid grid-cols-3 gap-3">
                  <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800 border border-slate-100 dark:border-slate-700">
                    <span className="text-[10px] text-slate-500 block uppercase font-semibold">Monthly Basic</span>
                    <span className="text-base font-bold text-slate-900 dark:text-white">₹{inspectUserSalary.monthly_basic_salary.toLocaleString()}</span>
                  </div>
                  <div className="p-3 rounded-xl bg-slate-50 dark:bg-slate-800 border border-slate-100 dark:border-slate-700">
                    <span className="text-[10px] text-slate-500 block uppercase font-semibold">Effective Days Worked</span>
                    <span className="text-base font-bold text-slate-900 dark:text-white">{inspectUserSalary.effective_working_days} days</span>
                  </div>
                  <div className="p-3 rounded-xl bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-800">
                    <span className="text-[10px] text-emerald-700 dark:text-emerald-300 block uppercase font-semibold">Net Payable</span>
                    <span className="text-base font-black text-emerald-700 dark:text-emerald-300">₹{inspectUserSalary.net_salary.toLocaleString()}</span>
                  </div>
                </div>

                {/* Rate breakdown card */}
                <div className="p-3.5 rounded-xl border border-slate-200 dark:border-slate-800 space-y-2">
                  <div className="font-semibold text-slate-900 dark:text-white flex items-center justify-between">
                    <span>Rate Structure: {inspectUserSalary.salary_schedule_name || "Unassigned"}</span>
                    <span className="text-emerald-600 font-bold">{inspectUserSalary.overtime_rate_multiplier}x Overtime</span>
                  </div>
                  <div className="grid grid-cols-3 gap-2 text-slate-600 dark:text-slate-400">
                    <div>Per Day: <strong>₹{inspectUserSalary.per_day_salary}</strong></div>
                    <div>Per Hour: <strong>₹{inspectUserSalary.per_hour_salary}</strong></div>
                    <div>OT Pay / Hr: <strong>₹{inspectUserSalary.overtime_hourly_salary}</strong></div>
                  </div>
                </div>

                {/* Attendance details */}
                <div className="p-3.5 rounded-xl border border-slate-200 dark:border-slate-800 space-y-2">
                  <div className="font-semibold text-slate-900 dark:text-white">
                    Attendance Summary ({monthTitle})
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                    <div className="p-2 rounded-lg bg-slate-50 dark:bg-slate-800">
                      <span className="text-[10px] text-slate-500 block">Full Days Present</span>
                      <strong className="text-slate-900 dark:text-white">{inspectUserSalary.present_days}</strong>
                    </div>
                    <div className="p-2 rounded-lg bg-slate-50 dark:bg-slate-800">
                      <span className="text-[10px] text-slate-500 block">Half-Day Leaves</span>
                      <strong className="text-amber-600">{inspectUserSalary.half_days}</strong>
                    </div>
                    <div className="p-2 rounded-lg bg-slate-50 dark:bg-slate-800">
                      <span className="text-[10px] text-slate-500 block">On Leave</span>
                      <strong className="text-rose-600">{inspectUserSalary.leave_days}</strong>
                    </div>
                    <div className="p-2 rounded-lg bg-slate-50 dark:bg-slate-800">
                      <span className="text-[10px] text-slate-500 block">Paid Leave</span>
                      <strong className="text-emerald-600">{inspectUserSalary.paid_leave_days ?? 0}</strong>
                    </div>
                    <div className="p-2 rounded-lg bg-slate-50 dark:bg-slate-800">
                      <span className="text-[10px] text-slate-500 block">Overtime Hours</span>
                      <strong className="text-indigo-600">{inspectUserSalary.total_overtime_hours} hrs</strong>
                    </div>
                  </div>
                </div>

                {/* Financial breakdown */}
                <div className="p-3.5 rounded-xl bg-slate-50 dark:bg-slate-800/60 space-y-2">
                  <div className="flex justify-between">
                    <span>Earned Basic ({inspectUserSalary.effective_working_days} days × ₹{inspectUserSalary.per_day_salary}):</span>
                    <strong className="text-slate-900 dark:text-white">₹{inspectUserSalary.earned_basic_salary}</strong>
                  </div>
                  {inspectUserSalary.half_days > 0 && (
                    <div className="flex justify-between text-amber-600">
                      <span>Half-Day Deductions ({inspectUserSalary.half_days} × 0.5 × ₹{inspectUserSalary.per_day_salary}):</span>
                      <strong>-₹{inspectUserSalary.half_day_deduction}</strong>
                    </div>
                  )}
                  <div className="flex justify-between text-indigo-600">
                    <span>Overtime ({inspectUserSalary.total_overtime_hours} hrs × ₹{inspectUserSalary.overtime_hourly_salary}):</span>
                    <strong>+₹{inspectUserSalary.overtime_pay}</strong>
                  </div>
                  <div className="pt-2 border-t border-slate-200 dark:border-slate-700 flex justify-between font-bold text-sm text-emerald-700 dark:text-emerald-300">
                    <span>Total Net Salary:</span>
                    <span>₹{inspectUserSalary.net_salary.toLocaleString()}</span>
                  </div>
                </div>
              </div>

              <div className="px-5 py-3 border-t border-slate-200 dark:border-slate-800 flex justify-end">
                <button
                  type="button"
                  onClick={() => setInspectUserSalary(null)}
                  className="px-4 py-2 text-xs font-semibold rounded-xl bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 text-slate-800 dark:text-slate-200 cursor-pointer"
                >
                  Close
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </ProtectedRoute>
  );
}
