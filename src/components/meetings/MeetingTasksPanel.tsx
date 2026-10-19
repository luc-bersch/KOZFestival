"use client";

import { useState, useTransition } from "react";
import { Check, ListChecks, Loader2, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { TaskDialog } from "@/components/tasks/TaskDialog";
import { TaskRow } from "@/components/tasks/TaskParts";
import type { CategoryDTO, MemberDTO, TaskDTO } from "@/lib/tasks/dto";
import { completeTaskInMeetingAction } from "@/app/(app)/festivals/[festivalId]/taken/actions";

function CompleteButton({ taskId, meetingId }: { taskId: string; meetingId: string }) {
  const [isPending, startTransition] = useTransition();
  return (
    <Button
      type="button"
      size="xs"
      variant="outline"
      disabled={isPending}
      className="border-emerald-200 text-emerald-700 hover:bg-emerald-50 dark:border-emerald-500/30 dark:text-emerald-400 dark:hover:bg-emerald-500/10"
      title="Taak is klaar — afvinken in deze vergadering"
      onClick={() => startTransition(() => completeTaskInMeetingAction(taskId, meetingId))}
    >
      {isPending ? <Loader2 className="animate-spin" /> : <Check />}
      Afvinken
    </Button>
  );
}

export function MeetingTasksPanel({
  festivalId,
  meetingId,
  tasks,
  categories,
  members,
}: {
  festivalId: string;
  meetingId: string;
  tasks: TaskDTO[];
  categories: CategoryDTO[];
  members: MemberDTO[];
}) {
  const [editing, setEditing] = useState<TaskDTO | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);

  const review = tasks.filter((t) => t.status === "review");
  const others = tasks.filter((t) => t.status !== "review" && t.status !== "done");
  const createdHere = tasks.filter((t) => t.sourceMeeting?.id === meetingId);
  const completedHere = tasks.filter((t) => t.completedMeeting?.id === meetingId);

  function open(task: TaskDTO | null) {
    setEditing(task);
    setDialogOpen(true);
  }

  function renderRows(list: TaskDTO[], withComplete: boolean) {
    return list.map((task) => (
      <TaskRow
        key={task.id}
        festivalId={festivalId}
        task={task}
        categories={categories}
        members={members}
        onOpen={open}
        trailing={withComplete ? <CompleteButton taskId={task.id} meetingId={meetingId} /> : null}
      />
    ));
  }

  return (
    <div className="flex flex-col gap-4">
      <Card className="overflow-hidden border-border/60 py-0">
        <CardHeader className="flex-row items-center justify-between border-b border-border/60 bg-muted/30 py-3">
          <CardTitle className="flex items-center gap-2 text-base">
            <ListChecks className="size-4 text-primary" />
            Taken doorlopen
          </CardTitle>
          <Button type="button" size="sm" onClick={() => open(null)}>
            <Plus />
            Nieuwe taak
          </Button>
        </CardHeader>
        <CardContent className="p-0">
          {review.length === 0 && others.length === 0 ? (
            <p className="px-4 py-6 text-center text-sm text-muted-foreground">
              Geen openstaande taken — alles is afgevinkt. 🎉
            </p>
          ) : (
            <>
              {review.length > 0 && (
                <div>
                  <p className="border-b border-border/60 bg-violet-50/60 px-4 py-2 text-xs font-medium text-violet-700 dark:bg-violet-500/10 dark:text-violet-300">
                    Klaar – te bespreken ({review.length})
                  </p>
                  <div className="divide-y divide-border/60">{renderRows(review, true)}</div>
                </div>
              )}
              {others.length > 0 && (
                <div>
                  <p className="border-y border-border/60 bg-muted/30 px-4 py-2 text-xs font-medium text-muted-foreground">
                    Nog lopend ({others.length})
                  </p>
                  <div className="divide-y divide-border/60">{renderRows(others, true)}</div>
                </div>
              )}
            </>
          )}
        </CardContent>
      </Card>

      {createdHere.length > 0 && (
        <Card className="overflow-hidden border-border/60 py-0">
          <CardHeader className="border-b border-border/60 bg-muted/30 py-3">
            <CardTitle className="text-sm">Nieuwe taken uit deze vergadering ({createdHere.length})</CardTitle>
          </CardHeader>
          <CardContent className="divide-y divide-border/60 p-0">
            {renderRows(createdHere, false)}
          </CardContent>
        </Card>
      )}

      {completedHere.length > 0 && (
        <Card className="overflow-hidden border-emerald-200/70 py-0 dark:border-emerald-500/30">
          <CardHeader className="border-b border-border/60 bg-emerald-50/60 py-3 dark:bg-emerald-500/10">
            <CardTitle className="text-sm text-emerald-700 dark:text-emerald-300">
              Afgevinkt in deze vergadering ({completedHere.length})
            </CardTitle>
          </CardHeader>
          <CardContent className="divide-y divide-border/60 p-0">
            {renderRows(completedHere, false)}
          </CardContent>
        </Card>
      )}

      <TaskDialog
        festivalId={festivalId}
        categories={categories}
        members={members}
        task={editing}
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        sourceMeetingId={meetingId}
      />
    </div>
  );
}
