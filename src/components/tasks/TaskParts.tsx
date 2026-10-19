"use client";

import { useTransition } from "react";
import Link from "next/link";
import { CalendarDays, CheckCircle2, RotateCcw, Users } from "lucide-react";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { MemberAvatar } from "@/components/common/MemberAvatar";
import {
  SETTABLE_STATUSES,
  categoryColorClass,
  taskStatusMeta,
  type TaskStatus,
} from "@/lib/tasks/constants";
import type { CategoryDTO, MemberDTO, TaskDTO } from "@/lib/tasks/dto";
import { daysFromToday, formatDayMonth } from "@/lib/format";
import {
  reopenTaskAction,
  setTaskStatusAction,
} from "@/app/(app)/festivals/[festivalId]/taken/actions";

export function TaskStatusBadge({ status }: { status: TaskStatus }) {
  const meta = taskStatusMeta[status];
  return (
    <Badge variant="outline" className={cn("gap-1.5", meta.badgeClass)}>
      <span className={cn("size-1.5 rounded-full", meta.dotClass)} />
      {meta.label}
    </Badge>
  );
}

// Inline status picker. "Afgerond" is intentionally not selectable — a task
// is only really done once it is checked off in a meeting.
export function TaskStatusSelect({ task }: { task: TaskDTO }) {
  const [isPending, startTransition] = useTransition();

  if (task.status === "done") {
    return (
      <Button
        type="button"
        variant="ghost"
        size="xs"
        disabled={isPending}
        title="Taak heropenen"
        onClick={() => startTransition(() => reopenTaskAction(task.id))}
      >
        <RotateCcw />
        Heropenen
      </Button>
    );
  }

  const meta = taskStatusMeta[task.status];
  return (
    <select
      value={task.status}
      disabled={isPending}
      aria-label="Status"
      onClick={(e) => e.stopPropagation()}
      onChange={(e) =>
        startTransition(() => setTaskStatusAction(task.id, e.target.value as TaskStatus))
      }
      className={cn(
        "h-6 max-w-40 cursor-pointer rounded-full border px-2 text-xs font-medium outline-none focus-visible:ring-2 focus-visible:ring-ring/50 disabled:opacity-60",
        meta.badgeClass
      )}
    >
      {SETTABLE_STATUSES.map((status) => (
        <option key={status} value={status}>
          {taskStatusMeta[status].label}
        </option>
      ))}
    </select>
  );
}

export function CategoryChip({ category }: { category: CategoryDTO | undefined }) {
  if (!category) return null;
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium",
        categoryColorClass(category.color)
      )}
    >
      {category.name}
    </span>
  );
}

export function DueDate({ date, done }: { date: string | null; done: boolean }) {
  if (!date) return null;
  const days = daysFromToday(date);
  const overdue = !done && days < 0;
  const soon = !done && days >= 0 && days <= 3;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 text-xs",
        overdue && "font-medium text-rose-600 dark:text-rose-400",
        soon && "font-medium text-amber-600 dark:text-amber-400",
        !overdue && !soon && "text-muted-foreground"
      )}
    >
      <CalendarDays className="size-3" />
      {formatDayMonth(date)}
    </span>
  );
}

export function TaskRow({
  festivalId,
  task,
  categories,
  members,
  onOpen,
  trailing,
  highlighted,
}: {
  festivalId: string;
  task: TaskDTO;
  categories: CategoryDTO[];
  members: MemberDTO[];
  onOpen: (task: TaskDTO) => void;
  trailing?: React.ReactNode;
  highlighted?: boolean;
}) {
  const category = categories.find((c) => c.id === task.categoryId);
  const assignee = members.find((m) => m.id === task.assigneeId);
  const done = task.status === "done";

  return (
    <div
      id={`taak-${task.id}`}
      className={cn(
        "group flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3 transition-colors hover:bg-muted/40",
        highlighted && "bg-amber-50 dark:bg-amber-500/10"
      )}
    >
      <TaskStatusSelect task={task} />
      <button
        type="button"
        onClick={() => onOpen(task)}
        className="min-w-0 flex-1 basis-56 text-left"
      >
        <span className={cn("block truncate text-sm font-medium", done && "text-muted-foreground line-through")}>
          {task.title}
        </span>
        <span className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
          {task.sourceMeeting && !done && (
            <span className="inline-flex items-center gap-1">
              <Users className="size-3" />
              {task.sourceMeeting.title}
            </span>
          )}
          {done && task.completedMeeting && (
            <span className="inline-flex items-center gap-1 text-emerald-600 dark:text-emerald-400">
              <CheckCircle2 className="size-3" />
              afgevinkt in{" "}
              <Link
                href={`/festivals/${festivalId}/vergaderingen/${task.completedMeeting.id}`}
                className="underline underline-offset-2"
                onClick={(e) => e.stopPropagation()}
              >
                {task.completedMeeting.title}
              </Link>
            </span>
          )}
        </span>
      </button>
      <div className="flex flex-wrap items-center gap-2">
        <CategoryChip category={category} />
        <DueDate date={task.dueDate} done={done} />
        {assignee ? (
          <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
            <MemberAvatar name={assignee.name} />
            <span className="hidden sm:inline">{assignee.name.split(" ")[0]}</span>
          </span>
        ) : (
          <span className="text-xs text-muted-foreground/60">niemand</span>
        )}
        {trailing}
      </div>
    </div>
  );
}
