"use client";

import { useState, useTransition } from "react";
import { Loader2, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import type { CategoryDTO, MemberDTO, TaskDTO } from "@/lib/tasks/dto";
import {
  createTaskAction,
  deleteTaskAction,
  updateTaskAction,
} from "@/app/(app)/festivals/[festivalId]/taken/actions";

interface Props {
  festivalId: string;
  categories: CategoryDTO[];
  members: MemberDTO[];
  // null = create a new task, otherwise edit this one.
  task: TaskDTO | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  // When created from a meeting, the task remembers where it came from.
  sourceMeetingId?: string;
}

export function TaskDialog(props: Props) {
  // Remount the form whenever the target task changes, so fields reset.
  return (
    <Dialog open={props.open} onOpenChange={props.onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <TaskForm key={props.task?.id ?? "new"} {...props} />
      </DialogContent>
    </Dialog>
  );
}

function TaskForm({
  festivalId,
  categories,
  members,
  task,
  onOpenChange,
  sourceMeetingId,
}: Props) {
  const [title, setTitle] = useState(task?.title ?? "");
  const [description, setDescription] = useState(task?.description ?? "");
  const [categoryId, setCategoryId] = useState(task?.categoryId ?? "");
  const [assigneeId, setAssigneeId] = useState(task?.assigneeId ?? "");
  const [dueDate, setDueDate] = useState(task?.dueDate ?? "");
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();

  function save() {
    if (!title.trim()) {
      setError("Geef de taak een titel.");
      return;
    }
    setError(null);
    startTransition(async () => {
      const input = {
        title,
        description,
        categoryId: categoryId || null,
        assigneeId: assigneeId || null,
        dueDate: dueDate || null,
        sourceMeetingId: sourceMeetingId ?? null,
      };
      if (task) await updateTaskAction(task.id, input);
      else await createTaskAction(festivalId, input);
      onOpenChange(false);
    });
  }

  function remove() {
    if (!task) return;
    if (!window.confirm("Weet je zeker dat je deze taak wilt verwijderen?")) return;
    startTransition(async () => {
      await deleteTaskAction(task.id);
      onOpenChange(false);
    });
  }

  return (
    <>
      <DialogHeader>
        <DialogTitle>{task ? "Taak bewerken" : "Nieuwe taak"}</DialogTitle>
        <DialogDescription>
          Koppel de taak aan een persoon, een categorie of allebei.
        </DialogDescription>
      </DialogHeader>

      <div className="flex flex-col gap-3">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="task-title">Titel</Label>
          <Input
            id="task-title"
            value={title}
            autoFocus
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Bijv. Offerte geluid opvragen"
            onKeyDown={(e) => {
              if (e.key === "Enter") save();
            }}
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="task-description">Toelichting</Label>
          <Textarea
            id="task-description"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Optioneel: wat moet er precies gebeuren?"
          />
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="task-category">Categorie</Label>
            <NativeSelect
              id="task-category"
              value={categoryId}
              onChange={(e) => setCategoryId(e.target.value)}
            >
              <option value="">Geen categorie</option>
              {categories.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </NativeSelect>
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="task-assignee">Toegewezen aan</Label>
            <NativeSelect
              id="task-assignee"
              value={assigneeId}
              onChange={(e) => setAssigneeId(e.target.value)}
            >
              <option value="">Niemand</option>
              {members.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name}
                </option>
              ))}
            </NativeSelect>
          </div>
        </div>
        <div className="flex flex-col gap-1.5 sm:w-1/2">
          <Label htmlFor="task-due">Deadline</Label>
          <Input
            id="task-due"
            type="date"
            value={dueDate}
            onChange={(e) => setDueDate(e.target.value)}
          />
        </div>
        {error && <p className="text-sm text-destructive">{error}</p>}
      </div>

      <DialogFooter className="sm:justify-between">
        {task ? (
          <Button type="button" variant="destructive" disabled={isPending} onClick={remove}>
            <Trash2 />
            Verwijderen
          </Button>
        ) : (
          <span />
        )}
        <div className="flex gap-2">
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
            Annuleren
          </Button>
          <Button type="button" disabled={isPending} onClick={save}>
            {isPending && <Loader2 className="animate-spin" />}
            {task ? "Opslaan" : "Taak toevoegen"}
          </Button>
        </div>
      </DialogFooter>
    </>
  );
}
