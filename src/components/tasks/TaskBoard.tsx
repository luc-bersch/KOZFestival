"use client";

import { useMemo, useState, useTransition } from "react";
import { ChevronDown, Loader2, Plus, Search } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { EmptyState } from "@/components/common/EmptyState";
import { TaskDialog } from "@/components/tasks/TaskDialog";
import { TaskRow } from "@/components/tasks/TaskParts";
import { TASK_STATUSES, taskStatusMeta, type TaskStatus } from "@/lib/tasks/constants";
import type { CategoryDTO, MemberDTO, TaskDTO } from "@/lib/tasks/dto";
import { fold } from "@/lib/search/text";
import { createTaskAction } from "@/app/(app)/festivals/[festivalId]/taken/actions";

type StatusFilter = "active" | "all" | TaskStatus;

function compareTasks(a: TaskDTO, b: TaskDTO) {
  if (a.dueDate && b.dueDate && a.dueDate !== b.dueDate) return a.dueDate.localeCompare(b.dueDate);
  if (a.dueDate && !b.dueDate) return -1;
  if (!a.dueDate && b.dueDate) return 1;
  return a.title.localeCompare(b.title, "nl");
}

export function TaskBoard({
  festivalId,
  tasks,
  categories,
  members,
  meMemberId,
  focusTaskId,
}: {
  festivalId: string;
  tasks: TaskDTO[];
  categories: CategoryDTO[];
  members: MemberDTO[];
  meMemberId: string | null;
  focusTaskId?: string;
}) {
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("active");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [assigneeFilter, setAssigneeFilter] = useState("");
  const [query, setQuery] = useState("");
  const [editing, setEditing] = useState<TaskDTO | null>(
    () => tasks.find((t) => t.id === focusTaskId) ?? null
  );
  const [dialogOpen, setDialogOpen] = useState(() => Boolean(focusTaskId && editing));
  const [creating, setCreating] = useState(false);

  const [quickTitle, setQuickTitle] = useState("");
  const [quickCategory, setQuickCategory] = useState("");
  const [quickAssignee, setQuickAssignee] = useState("");
  const [isAdding, startAdding] = useTransition();

  const filtered = useMemo(() => {
    const q = fold(query.trim());
    return tasks.filter((task) => {
      if (statusFilter === "active" && task.status === "done") return false;
      if (statusFilter !== "active" && statusFilter !== "all" && task.status !== statusFilter) {
        return false;
      }
      if (categoryFilter && task.categoryId !== categoryFilter) return false;
      if (assigneeFilter === "none" && task.assigneeId) return false;
      if (assigneeFilter && assigneeFilter !== "none" && task.assigneeId !== assigneeFilter) {
        return false;
      }
      if (q && !fold(`${task.title} ${task.description}`).includes(q)) return false;
      return true;
    });
  }, [tasks, statusFilter, categoryFilter, assigneeFilter, query]);

  const groups = TASK_STATUSES.map((status) => ({
    status,
    tasks: filtered.filter((t) => t.status === status).sort(compareTasks),
  })).filter((group) => group.tasks.length > 0);

  const counts = {
    active: tasks.filter((t) => t.status !== "done").length,
    review: tasks.filter((t) => t.status === "review").length,
    done: tasks.filter((t) => t.status === "done").length,
  };

  function openTask(task: TaskDTO) {
    setCreating(false);
    setEditing(task);
    setDialogOpen(true);
  }

  function quickAdd() {
    const title = quickTitle.trim();
    if (!title) return;
    startAdding(async () => {
      await createTaskAction(festivalId, {
        title,
        categoryId: quickCategory || null,
        assigneeId: quickAssignee || null,
      });
      setQuickTitle("");
    });
  }

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center gap-2 rounded-xl border border-border/60 bg-card p-3">
        <Plus className="size-4 shrink-0 text-muted-foreground" />
        <Input
          value={quickTitle}
          onChange={(e) => setQuickTitle(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") quickAdd();
          }}
          placeholder="Nieuwe taak… (Enter om toe te voegen)"
          className="h-9 min-w-48 flex-1 border-0 bg-transparent shadow-none focus-visible:ring-0"
        />
        <NativeSelect
          value={quickCategory}
          onChange={(e) => setQuickCategory(e.target.value)}
          className="w-44"
          aria-label="Categorie"
        >
          <option value="">Categorie</option>
          {categories.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </NativeSelect>
        <NativeSelect
          value={quickAssignee}
          onChange={(e) => setQuickAssignee(e.target.value)}
          className="w-40"
          aria-label="Toegewezen aan"
        >
          <option value="">Wie?</option>
          {members.map((m) => (
            <option key={m.id} value={m.id}>
              {m.name}
            </option>
          ))}
        </NativeSelect>
        <Button type="button" disabled={isAdding || !quickTitle.trim()} onClick={quickAdd}>
          {isAdding && <Loader2 className="animate-spin" />}
          Toevoegen
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={() => {
            setEditing(null);
            setCreating(true);
            setDialogOpen(true);
          }}
        >
          Met details…
        </Button>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-48 flex-1 sm:max-w-xs">
          <Search className="absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Zoek in taken"
            className="pl-8"
          />
        </div>
        <div className="flex flex-wrap items-center gap-1 rounded-lg bg-muted p-1 text-sm">
          {(
            [
              ["active", `Openstaand (${counts.active})`],
              ["review", `Te bespreken (${counts.review})`],
              ["done", `Afgerond (${counts.done})`],
              ["all", "Alles"],
            ] as [StatusFilter, string][]
          ).map(([value, label]) => (
            <button
              key={value}
              type="button"
              onClick={() => setStatusFilter(value)}
              className={cn(
                "rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
                statusFilter === value
                  ? "bg-background text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              {label}
            </button>
          ))}
        </div>
        <NativeSelect
          value={categoryFilter}
          onChange={(e) => setCategoryFilter(e.target.value)}
          className="w-48"
          aria-label="Filter op categorie"
        >
          <option value="">Alle categorieën</option>
          {categories.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </NativeSelect>
        <NativeSelect
          value={assigneeFilter}
          onChange={(e) => setAssigneeFilter(e.target.value)}
          className="w-44"
          aria-label="Filter op persoon"
        >
          <option value="">Iedereen</option>
          {meMemberId && <option value={meMemberId}>Mijn taken</option>}
          <option value="none">Niet toegewezen</option>
          {members
            .filter((m) => m.id !== meMemberId)
            .map((m) => (
              <option key={m.id} value={m.id}>
                {m.name}
              </option>
            ))}
        </NativeSelect>
      </div>

      {groups.length === 0 ? (
        <EmptyState>
          {tasks.length === 0
            ? "Nog geen taken. Voeg er hierboven een toe, of maak ze tijdens een vergadering aan."
            : "Geen taken die aan deze filters voldoen."}
        </EmptyState>
      ) : (
        <div className="flex flex-col gap-4">
          {groups.map((group) => (
            <TaskGroup
              key={group.status}
              status={group.status}
              defaultOpen={group.status !== "done" || statusFilter === "done"}
            >
              {group.tasks.map((task) => (
                <TaskRow
                  key={task.id}
                  festivalId={festivalId}
                  task={task}
                  categories={categories}
                  members={members}
                  onOpen={openTask}
                  highlighted={task.id === focusTaskId}
                />
              ))}
            </TaskGroup>
          ))}
        </div>
      )}

      <TaskDialog
        festivalId={festivalId}
        categories={categories}
        members={members}
        task={creating ? null : editing}
        open={dialogOpen}
        onOpenChange={setDialogOpen}
      />
    </div>
  );
}

function TaskGroup({
  status,
  defaultOpen,
  children,
}: {
  status: TaskStatus;
  defaultOpen: boolean;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const meta = taskStatusMeta[status];
  const count = Array.isArray(children) ? children.length : 1;
  return (
    <section className="overflow-hidden rounded-xl border border-border/60 bg-card">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 border-b border-border/60 bg-muted/30 px-4 py-2.5 text-left"
      >
        <span className={cn("size-2 rounded-full", meta.dotClass)} />
        <span className="text-sm font-medium">{meta.label}</span>
        <span className="text-xs text-muted-foreground">{count}</span>
        <span className="ml-2 hidden text-xs text-muted-foreground sm:inline">{meta.hint}</span>
        <ChevronDown
          className={cn("ml-auto size-4 text-muted-foreground transition-transform", !open && "-rotate-90")}
        />
      </button>
      {open && <div className="divide-y divide-border/60">{children}</div>}
    </section>
  );
}
