import React from "react";
import { CheckCircle2, Clock, PlayCircle, AlertCircle, XCircle } from "lucide-react";
import { TaskStatus } from "@/lib/types";

interface StatusBadgeProps {
  status: TaskStatus;
  className?: string;
}

export const StatusBadge: React.FC<StatusBadgeProps> = ({ status, className = "" }) => {
  const getBadgeConfig = () => {
    switch (status) {
      case "PENDING":
        return {
          label: "To Do",
          icon: Clock,
          classes: "bg-slate-100 text-slate-700 border-slate-200/80 dark:bg-slate-800/80 dark:text-slate-300 dark:border-slate-700",
        };
      case "IN_PROGRESS":
        return {
          label: "In Progress",
          icon: PlayCircle,
          classes: "bg-blue-50 text-blue-700 border-blue-200/80 dark:bg-blue-950/60 dark:text-blue-300 dark:border-blue-800/80",
        };
      case "PENDING_APPROVAL":
        return {
          label: "Awaiting Approval",
          icon: AlertCircle,
          classes: "bg-amber-50 text-amber-700 border-amber-200/80 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800/80",
        };
      case "COMPLETED":
        return {
          label: "Completed",
          icon: CheckCircle2,
          classes: "bg-emerald-50 text-emerald-700 border-emerald-200/80 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800/80",
        };
      case "CANCELLED":
        return {
          label: "Cancelled",
          icon: XCircle,
          classes: "bg-rose-50 text-rose-700 border-rose-200/80 dark:bg-rose-950/60 dark:text-rose-300 dark:border-rose-800/80",
        };
      default:
        return {
          label: status,
          icon: Clock,
          classes: "bg-slate-100 text-slate-700 border-slate-200/80 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700",
        };
    }
  };

  const { label, icon: Icon, classes } = getBadgeConfig();

  return (
    <span
      className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-semibold tracking-tight whitespace-nowrap border shadow-2xs ${classes} ${className}`}
    >
      <Icon className="w-3 h-3 shrink-0" />
      <span>{label}</span>
    </span>
  );
};

