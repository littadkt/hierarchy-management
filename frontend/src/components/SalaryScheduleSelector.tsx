"use client";

import React, { useEffect, useState } from "react";
import {
  Banknote,
  Plus,
  Pencil,
  Trash2,
  X,
  AlertCircle,
  Clock,
  Calendar,
  Calculator,
  CheckCircle2,
} from "lucide-react";
import { salarySchedulesApi, getErrorMessage } from "@/lib/api";
import { SalarySchedule, SalaryScheduleCreate, SalaryScheduleUpdate } from "@/lib/types";

interface SalaryScheduleSelectorProps {
  value?: string | null;
  onChange: (scheduleId: string | null, schedule?: SalarySchedule | null) => void;
  canManage?: boolean;
  showLiveBreakdown?: boolean;
  compact?: boolean;
  required?: boolean;
  refreshTrigger?: number;
}

export const SalaryScheduleSelector: React.FC<SalaryScheduleSelectorProps> = ({
  value = "",
  onChange,
  canManage = false,
  showLiveBreakdown = true,
  compact = false,
  required = false,
  refreshTrigger = 0,
}) => {
  const [schedules, setSchedules] = useState<SalarySchedule[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Modal State for New / Update
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [modalMode, setModalMode] = useState<"create" | "update">("create");
  const [editingId, setEditingId] = useState<string | null>(null);

  // Form Fields
  const [formName, setFormName] = useState("");
  const [formBasicSalary, setFormBasicSalary] = useState<number>(10000);
  const [formWorkingDays, setFormWorkingDays] = useState<number>(26);
  const [formDailyHours, setFormDailyHours] = useState<number>(9);
  const [formOtMultiplier, setFormOtMultiplier] = useState<number>(1.25);
  const [formDescription, setFormDescription] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [modalError, setModalError] = useState<string | null>(null);

  // Deleting State
  const [deleting, setDeleting] = useState(false);

  const loadSchedules = async (selectAfterId?: string) => {
    setLoading(true);
    setError(null);
    try {
      const data = await salarySchedulesApi.list();
      setSchedules(data);
      if (selectAfterId) {
        const found = data.find((s) => s.id === selectAfterId);
        onChange(selectAfterId, found || null);
      }
    } catch (err: any) {
      setError(getErrorMessage(err, "Failed to load salary schedules"));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadSchedules();
  }, [refreshTrigger]);

  const selectedSchedule = schedules.find((s) => s.id === (value || ""));

  const handleSelectChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const val = e.target.value;
    if (!val) {
      onChange(null, null);
    } else {
      const found = schedules.find((s) => s.id === val);
      onChange(val, found || null);
    }
  };

  const openCreateModal = () => {
    setModalMode("create");
    setEditingId(null);
    setFormName("");
    setFormBasicSalary(10000);
    setFormWorkingDays(26);
    setFormDailyHours(9);
    setFormOtMultiplier(1.25);
    setFormDescription("");
    setModalError(null);
    setIsModalOpen(true);
  };

  const openUpdateModal = () => {
    if (!selectedSchedule) return;
    setModalMode("update");
    setEditingId(selectedSchedule.id);
    setFormName(selectedSchedule.name);
    setFormBasicSalary(selectedSchedule.monthly_basic_salary);
    setFormWorkingDays(selectedSchedule.monthly_working_days);
    setFormDailyHours(selectedSchedule.daily_working_hours);
    setFormOtMultiplier(selectedSchedule.overtime_rate_multiplier);
    setFormDescription(selectedSchedule.description || "");
    setModalError(null);
    setIsModalOpen(true);
  };

  const handleDelete = async () => {
    if (!selectedSchedule) return;
    const confirmMsg = `Are you sure you want to delete "${selectedSchedule.name}"? Users assigned to this schedule will be unlinked safely.`;
    if (!window.confirm(confirmMsg)) return;

    setDeleting(true);
    try {
      await salarySchedulesApi.delete(selectedSchedule.id);
      onChange(null, null);
      await loadSchedules();
    } catch (err: any) {
      alert(getErrorMessage(err, "Failed to delete salary schedule"));
    } finally {
      setDeleting(false);
    }
  };

  // Live calculations for modal
  const calcPerDay =
    formWorkingDays > 0 ? Math.round((formBasicSalary / formWorkingDays) * 100) / 100 : 0;
  const calcPerHour =
    formDailyHours > 0 ? Math.round((calcPerDay / formDailyHours) * 100) / 100 : 0;
  const calcOtHourly = Math.round(calcPerHour * formOtMultiplier * 100) / 100;

  const handleSubmitModal = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!formName.trim()) {
      setModalError("Please provide a schedule name.");
      return;
    }
    if (formBasicSalary <= 0 || formWorkingDays <= 0 || formDailyHours <= 0 || formOtMultiplier <= 0) {
      setModalError("Salary, working days, daily hours, and overtime rate must be greater than zero.");
      return;
    }

    setSubmitting(true);
    setModalError(null);

    try {
      if (modalMode === "create") {
        const payload: SalaryScheduleCreate = {
          name: formName.trim(),
          monthly_basic_salary: Number(formBasicSalary),
          monthly_working_days: Number(formWorkingDays),
          daily_working_hours: Number(formDailyHours),
          overtime_rate_multiplier: Number(formOtMultiplier),
          description: formDescription.trim() || null,
          is_active: true,
        };
        const created = await salarySchedulesApi.create(payload);
        await loadSchedules(created.id);
      } else if (editingId) {
        const payload: SalaryScheduleUpdate = {
          name: formName.trim(),
          monthly_basic_salary: Number(formBasicSalary),
          monthly_working_days: Number(formWorkingDays),
          daily_working_hours: Number(formDailyHours),
          overtime_rate_multiplier: Number(formOtMultiplier),
          description: formDescription.trim() || null,
        };
        const updated = await salarySchedulesApi.update(editingId, payload);
        await loadSchedules(updated.id);
      }
      setIsModalOpen(false);
    } catch (err: any) {
      setModalError(getErrorMessage(err, "Failed to save salary schedule"));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-2">
      {/* Label and Actions */}
      <div className="flex items-center justify-between gap-2">
        <label className="text-xs font-semibold text-slate-700 dark:text-slate-300 flex items-center gap-1.5">
          <Banknote className="w-4 h-4 text-emerald-600 dark:text-emerald-400" />
          <span>Salary Schedule {required && <span className="text-rose-500">*</span>}</span>
        </label>

        {canManage && (
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={openCreateModal}
              className="inline-flex items-center gap-1 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 dark:text-emerald-300 bg-emerald-50 dark:bg-emerald-950/40 hover:bg-emerald-100 dark:hover:bg-emerald-900/60 border border-emerald-200 dark:border-emerald-800 rounded-md transition-colors cursor-pointer"
              title="Create new salary schedule"
            >
              <Plus className="w-3 h-3" />
              <span>New</span>
            </button>

            {selectedSchedule && (
              <>
                <button
                  type="button"
                  onClick={openUpdateModal}
                  className="inline-flex items-center gap-1 px-2 py-0.5 text-[11px] font-semibold text-blue-700 dark:text-blue-300 bg-blue-50 dark:bg-blue-950/40 hover:bg-blue-100 dark:hover:bg-blue-900/60 border border-blue-200 dark:border-blue-800 rounded-md transition-colors cursor-pointer"
                  title="Update selected salary schedule"
                >
                  <Pencil className="w-3 h-3" />
                  <span>Update</span>
                </button>

                <button
                  type="button"
                  onClick={handleDelete}
                  disabled={deleting}
                  className="inline-flex items-center gap-1 px-2 py-0.5 text-[11px] font-semibold text-rose-700 dark:text-rose-300 bg-rose-50 dark:bg-rose-950/40 hover:bg-rose-100 dark:hover:bg-rose-900/60 border border-rose-200 dark:border-rose-800 rounded-md transition-colors cursor-pointer disabled:opacity-50"
                  title="Delete selected salary schedule"
                >
                  <Trash2 className="w-3 h-3" />
                  <span>{deleting ? "Deleting..." : "Delete"}</span>
                </button>
              </>
            )}
          </div>
        )}
      </div>

      {/* Dropdown Selector */}
      <div className="relative">
        <select
          value={value || ""}
          onChange={handleSelectChange}
          required={required}
          disabled={loading}
          className="w-full px-3.5 py-2 text-sm rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-emerald-500 transition-all cursor-pointer"
        >
          <option value="">-- Select Salary Schedule --</option>
          {schedules.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name} (Basic: ₹{s.monthly_basic_salary.toLocaleString()} | Day: ₹{s.per_day_salary} | OT: {s.overtime_rate_multiplier}x [₹{s.overtime_hourly_salary}/hr])
            </option>
          ))}
        </select>
      </div>

      {/* Live Calculated Breakdown Card */}
      {showLiveBreakdown && selectedSchedule && (
        <div className="p-3 rounded-xl border border-emerald-200 dark:border-emerald-800/60 bg-emerald-50/50 dark:bg-emerald-950/20 text-xs space-y-2">
          <div className="flex items-center justify-between font-semibold text-emerald-900 dark:text-emerald-200">
            <span className="flex items-center gap-1.5">
              <Calculator className="w-3.5 h-3.5 text-emerald-600 dark:text-emerald-400" />
              {selectedSchedule.name}
            </span>
            <span className="px-2 py-0.5 text-[10px] font-bold rounded-full bg-emerald-200/60 dark:bg-emerald-800/60 text-emerald-800 dark:text-emerald-200">
              Active Schedule
            </span>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 pt-1 border-t border-emerald-200/60 dark:border-emerald-800/40">
            <div>
              <p className="text-[10px] text-slate-500 dark:text-slate-400 uppercase tracking-wider font-semibold">Monthly Basic</p>
              <p className="font-bold text-slate-800 dark:text-slate-100">₹{selectedSchedule.monthly_basic_salary.toLocaleString()}</p>
            </div>
            <div>
              <p className="text-[10px] text-slate-500 dark:text-slate-400 uppercase tracking-wider font-semibold">Working Days</p>
              <p className="font-bold text-slate-800 dark:text-slate-100">{selectedSchedule.monthly_working_days} days/mo</p>
            </div>
            <div>
              <p className="text-[10px] text-slate-500 dark:text-slate-400 uppercase tracking-wider font-semibold">Daily Shift</p>
              <p className="font-bold text-slate-800 dark:text-slate-100">{selectedSchedule.daily_working_hours} hrs/day</p>
            </div>
            <div>
              <p className="text-[10px] text-slate-500 dark:text-slate-400 uppercase tracking-wider font-semibold">OT Multiplier</p>
              <p className="font-bold text-emerald-700 dark:text-emerald-300">{selectedSchedule.overtime_rate_multiplier}x</p>
            </div>
          </div>

          <div className="grid grid-cols-3 gap-2 pt-1.5 bg-white/70 dark:bg-slate-900/50 p-2 rounded-lg border border-emerald-100 dark:border-emerald-900/40">
            <div>
              <span className="text-[10px] text-slate-500 dark:text-slate-400 block">Per Day Salary:</span>
              <span className="font-bold text-emerald-700 dark:text-emerald-300 text-xs">
                ₹{selectedSchedule.per_day_salary}
              </span>
              <span className="text-[9px] text-slate-400 block">({selectedSchedule.monthly_basic_salary} ÷ {selectedSchedule.monthly_working_days})</span>
            </div>
            <div>
              <span className="text-[10px] text-slate-500 dark:text-slate-400 block">Per Hour Salary:</span>
              <span className="font-bold text-emerald-700 dark:text-emerald-300 text-xs">
                ₹{selectedSchedule.per_hour_salary}
              </span>
              <span className="text-[9px] text-slate-400 block">({selectedSchedule.per_day_salary} ÷ {selectedSchedule.daily_working_hours}h)</span>
            </div>
            <div>
              <span className="text-[10px] text-slate-500 dark:text-slate-400 block">Overtime Pay / Hr:</span>
              <span className="font-bold text-emerald-700 dark:text-emerald-300 text-xs">
                ₹{selectedSchedule.overtime_hourly_salary}
              </span>
              <span className="text-[9px] text-slate-400 block">({selectedSchedule.overtime_rate_multiplier}x × ₹{selectedSchedule.per_hour_salary})</span>
            </div>
          </div>
        </div>
      )}

      {/* Modal for New / Update Salary Schedule */}
      {isModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/60 backdrop-blur-xs animate-in fade-in">
          <div className="w-full max-w-lg bg-white dark:bg-slate-900 rounded-2xl shadow-2xl border border-slate-200 dark:border-slate-800 overflow-hidden flex flex-col max-h-[90vh]">
            {/* Header */}
            <div className="px-5 py-4 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <div className="p-2 rounded-xl bg-emerald-100 dark:bg-emerald-950/60 text-emerald-600 dark:text-emerald-400">
                  <Banknote className="w-5 h-5" />
                </div>
                <div>
                  <h3 className="text-base font-bold text-slate-900 dark:text-white">
                    {modalMode === "create" ? "New Salary Schedule" : "Update Salary Schedule"}
                  </h3>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Configure basic salary, monthly days, daily hours, and overtime rates.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setIsModalOpen(false)}
                className="p-1.5 rounded-lg text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 cursor-pointer"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {/* Form */}
            <form onSubmit={handleSubmitModal} className="p-5 space-y-4 overflow-y-auto">
              {modalError && (
                <div className="p-3 text-xs rounded-xl bg-rose-50 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-800 text-rose-700 dark:text-rose-300 flex items-center gap-2">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{modalError}</span>
                </div>
              )}

              {/* Schedule Name */}
              <div>
                <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
                  Schedule Name *
                </label>
                <input
                  type="text"
                  required
                  placeholder="e.g. Standard 10K / 26 Days / 9 Hrs / 1.25x OT"
                  value={formName}
                  onChange={(e) => setFormName(e.target.value)}
                  className="w-full px-3.5 py-2 text-sm rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-emerald-500"
                />
              </div>

              {/* Grid 2x2 for parameters */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                <div>
                  <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
                    Monthly Basic Salary (₹) *
                  </label>
                  <input
                    type="number"
                    min="1"
                    step="0.01"
                    required
                    placeholder="10000"
                    value={formBasicSalary}
                    onChange={(e) => setFormBasicSalary(Number(e.target.value))}
                    className="w-full px-3.5 py-2 text-sm rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-emerald-500"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
                    Monthly Working Days *
                  </label>
                  <input
                    type="number"
                    min="1"
                    max="31"
                    step="0.5"
                    required
                    placeholder="26"
                    value={formWorkingDays}
                    onChange={(e) => setFormWorkingDays(Number(e.target.value))}
                    className="w-full px-3.5 py-2 text-sm rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-emerald-500"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
                    Daily Working Hours *
                  </label>
                  <input
                    type="number"
                    min="1"
                    max="24"
                    step="0.5"
                    required
                    placeholder="9"
                    value={formDailyHours}
                    onChange={(e) => setFormDailyHours(Number(e.target.value))}
                    className="w-full px-3.5 py-2 text-sm rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-emerald-500"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
                    Overtime Hourly Rate (Multiplier) *
                  </label>
                  <input
                    type="number"
                    min="0.1"
                    step="0.05"
                    required
                    placeholder="1.25"
                    value={formOtMultiplier}
                    onChange={(e) => setFormOtMultiplier(Number(e.target.value))}
                    className="w-full px-3.5 py-2 text-sm rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-emerald-500"
                  />
                </div>
              </div>

              {/* Live Preview Box */}
              <div className="p-3.5 rounded-xl border border-emerald-200 dark:border-emerald-800/80 bg-emerald-50/70 dark:bg-emerald-950/30 text-xs space-y-2">
                <div className="font-semibold text-emerald-900 dark:text-emerald-200 flex items-center gap-1.5">
                  <Calculator className="w-4 h-4 text-emerald-600 dark:text-emerald-400" />
                  <span>Automatic Calculations Preview</span>
                </div>
                <div className="grid grid-cols-3 gap-2">
                  <div className="p-2 rounded-lg bg-white dark:bg-slate-800 border border-emerald-100 dark:border-emerald-900/40">
                    <span className="text-[10px] text-slate-500 dark:text-slate-400 block font-medium">Per Day Salary</span>
                    <span className="text-sm font-bold text-emerald-700 dark:text-emerald-300">₹{calcPerDay}</span>
                    <span className="text-[9px] text-slate-400 block">({formBasicSalary} ÷ {formWorkingDays})</span>
                  </div>
                  <div className="p-2 rounded-lg bg-white dark:bg-slate-800 border border-emerald-100 dark:border-emerald-900/40">
                    <span className="text-[10px] text-slate-500 dark:text-slate-400 block font-medium">Per Hour Salary</span>
                    <span className="text-sm font-bold text-emerald-700 dark:text-emerald-300">₹{calcPerHour}</span>
                    <span className="text-[9px] text-slate-400 block">({calcPerDay} ÷ {formDailyHours}h)</span>
                  </div>
                  <div className="p-2 rounded-lg bg-white dark:bg-slate-800 border border-emerald-100 dark:border-emerald-900/40">
                    <span className="text-[10px] text-slate-500 dark:text-slate-400 block font-medium">Overtime / Hour</span>
                    <span className="text-sm font-bold text-emerald-700 dark:text-emerald-300">₹{calcOtHourly}</span>
                    <span className="text-[9px] text-slate-400 block">({formOtMultiplier}x × ₹{calcPerHour})</span>
                  </div>
                </div>
              </div>

              {/* Description */}
              <div>
                <label className="block text-xs font-semibold text-slate-700 dark:text-slate-300 mb-1">
                  Description / Notes (Optional)
                </label>
                <input
                  type="text"
                  placeholder="e.g. Standard general shift contract terms"
                  value={formDescription}
                  onChange={(e) => setFormDescription(e.target.value)}
                  className="w-full px-3.5 py-2 text-sm rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-emerald-500"
                />
              </div>

              {/* Actions */}
              <div className="pt-3 border-t border-slate-200 dark:border-slate-800 flex items-center justify-end gap-2.5">
                <button
                  type="button"
                  onClick={() => setIsModalOpen(false)}
                  className="px-4 py-2 text-xs font-semibold rounded-xl border border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={submitting}
                  className="px-4 py-2 text-xs font-semibold rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white shadow-sm disabled:opacity-50 cursor-pointer flex items-center gap-1.5"
                >
                  {submitting ? "Saving..." : modalMode === "create" ? "Create Schedule" : "Save Changes"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
