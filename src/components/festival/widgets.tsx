import Link from "next/link";
import { ArrowRight, CalendarClock, CheckCircle2, Gavel } from "lucide-react";
import type { Decision, FestivalMember, Meeting, Task, TaskCategory } from "@prisma/client";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { MemberAvatar } from "@/components/common/MemberAvatar";
import { CategoryChip, DueDate } from "@/components/tasks/TaskParts";
import { cn } from "@/lib/utils";
import { isTaskStatus, taskStatusMeta } from "@/lib/tasks/constants";
import { formatDate, formatDateShort, formatTime, relativeDays } from "@/lib/format";

type OpenTask = Task & {
  category: TaskCategory | null;
  assignee: FestivalMember | null;
  festival?: { name: string };
};

export function OpenTasksCard({
  festivalId,
  tasks,
  total,
  title = "Openstaande taken",
  showFestival,
}: {
  festivalId?: string;
  tasks: OpenTask[];
  total: number;
  title?: string;
  showFestival?: boolean;
}) {
  return (
    <Card className="overflow-hidden border-border/60 py-0">
      <CardHeader className="flex-row items-center justify-between border-b border-border/60 py-3">
        <CardTitle className="text-base">
          {title} <span className="text-sm font-normal text-muted-foreground">({total})</span>
        </CardTitle>
        {festivalId && (
          <Link
            href={`/festivals/${festivalId}/taken`}
            className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
          >
            Alle taken <ArrowRight className="size-3.5" />
          </Link>
        )}
      </CardHeader>
      <CardContent className="p-0">
        {tasks.length === 0 ? (
          <p className="flex items-center justify-center gap-2 px-4 py-8 text-sm text-muted-foreground">
            <CheckCircle2 className="size-4 text-emerald-500" />
            Geen openstaande taken.
          </p>
        ) : (
          <div className="divide-y divide-border/60">
            {tasks.map((task) => {
              const status = isTaskStatus(task.status) ? task.status : "open";
              return (
                <Link
                  key={task.id}
                  href={`/festivals/${task.festivalId}/taken?taak=${task.id}`}
                  className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-4 py-2.5 transition-colors hover:bg-muted/40"
                >
                  <span
                    className={cn("size-2 shrink-0 rounded-full", taskStatusMeta[status].dotClass)}
                    title={taskStatusMeta[status].label}
                  />
                  <span className="min-w-0 flex-1 basis-48 truncate text-sm font-medium">
                    {task.title}
                    {showFestival && task.festival && (
                      <span className="font-normal text-muted-foreground"> · {task.festival.name}</span>
                    )}
                  </span>
                  <CategoryChip
                    category={
                      task.category
                        ? { id: task.category.id, name: task.category.name, color: task.category.color }
                        : undefined
                    }
                  />
                  <DueDate date={task.dueDate ? task.dueDate.toISOString().slice(0, 10) : null} done={false} />
                  {task.assignee && <MemberAvatar name={task.assignee.name} />}
                </Link>
              );
            })}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export function UpcomingMeetingsCard({
  festivalId,
  meetings,
  showFestival,
}: {
  festivalId?: string;
  meetings: (Meeting & { festival?: { name: string } })[];
  showFestival?: boolean;
}) {
  return (
    <Card className="overflow-hidden border-border/60 py-0">
      <CardHeader className="flex-row items-center justify-between border-b border-border/60 py-3">
        <CardTitle className="text-base">Eerstvolgende vergaderingen</CardTitle>
        {festivalId && (
          <Link
            href={`/festivals/${festivalId}/vergaderingen`}
            className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
          >
            Alle vergaderingen <ArrowRight className="size-3.5" />
          </Link>
        )}
      </CardHeader>
      <CardContent className="p-0">
        {meetings.length === 0 ? (
          <p className="px-4 py-8 text-center text-sm text-muted-foreground">
            Geen geplande vergaderingen.
          </p>
        ) : (
          <div className="divide-y divide-border/60">
            {meetings.map((meeting) => (
              <Link
                key={meeting.id}
                href={`/festivals/${meeting.festivalId}/vergaderingen/${meeting.id}`}
                className="flex items-center gap-3 px-4 py-3 transition-colors hover:bg-muted/40"
              >
                <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-accent text-accent-foreground">
                  <CalendarClock className="size-4" />
                </div>
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium">
                    {meeting.title}
                    {showFestival && meeting.festival && (
                      <span className="font-normal text-muted-foreground"> · {meeting.festival.name}</span>
                    )}
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {formatDate(meeting.date)} · {formatTime(meeting.date)} · {relativeDays(meeting.date)}
                  </p>
                </div>
              </Link>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export function RecentDecisionsCard({
  festivalId,
  decisions,
}: {
  festivalId: string;
  decisions: (Decision & { meeting: Pick<Meeting, "id" | "title" | "date"> })[];
}) {
  return (
    <Card className="overflow-hidden border-border/60 py-0">
      <CardHeader className="border-b border-border/60 py-3">
        <CardTitle className="flex items-center gap-2 text-base">
          <Gavel className="size-4 text-primary" />
          Laatste besluiten
        </CardTitle>
      </CardHeader>
      <CardContent className="p-0">
        {decisions.length === 0 ? (
          <p className="px-4 py-8 text-center text-sm text-muted-foreground">
            Nog geen besluiten vastgelegd.
          </p>
        ) : (
          <div className="divide-y divide-border/60">
            {decisions.map((decision) => (
              <Link
                key={decision.id}
                href={`/festivals/${festivalId}/vergaderingen/${decision.meeting.id}#besluit-${decision.id}`}
                className="block px-4 py-2.5 transition-colors hover:bg-muted/40"
              >
                <p className="line-clamp-2 text-sm">{decision.text}</p>
                <p className="mt-0.5 text-xs text-muted-foreground">
                  {decision.meeting.title} · {formatDateShort(decision.meeting.date)}
                </p>
              </Link>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
