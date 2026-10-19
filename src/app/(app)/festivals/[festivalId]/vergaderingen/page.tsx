import Link from "next/link";
import type { Prisma } from "@prisma/client";
import { CalendarClock, CheckSquare, Gavel, MapPin, Search, Users } from "lucide-react";
import { prisma } from "@/lib/prisma";
import { requireFestivalPage } from "@/lib/festivals/access";
import { PageHeader } from "@/components/common/PageHeader";
import { EmptyState } from "@/components/common/EmptyState";
import { NewMeetingButton } from "@/components/meetings/NewMeetingButton";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatDate, formatTime, nowFloating, relativeDays } from "@/lib/format";

const meetingInclude = {
  festivalYear: true,
  _count: { select: { decisions: true, createdTasks: true, completedTasks: true } },
  attendees: { where: { present: true }, select: { memberId: true } },
} satisfies Prisma.MeetingInclude;

export default async function MeetingsPage({
  params,
}: {
  params: Promise<{ festivalId: string }>;
}) {
  const { festivalId } = await params;
  const { festival } = await requireFestivalPage(festivalId);

  const [meetings, years] = await Promise.all([
    prisma.meeting.findMany({
      where: { festivalId },
      orderBy: { date: "desc" },
      include: meetingInclude,
    }),
    prisma.festivalYear.findMany({ where: { festivalId }, orderBy: { year: "desc" } }),
  ]);

  const now = nowFloating();
  // A meeting stays "upcoming" until the day after it takes place.
  const startOfToday = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()));
  const upcoming = meetings
    .filter((m) => m.date >= startOfToday && m.status === "planned")
    .sort((a, b) => a.date.getTime() - b.date.getTime());
  const past = meetings.filter((m) => !upcoming.includes(m));

  return (
    <div className="mx-auto flex w-full max-w-4xl flex-1 flex-col gap-6 p-6 md:p-8">
      <PageHeader
        eyebrow={festival.name}
        title="Vergaderingen"
        description="Notulen, besluiten en de taken die eruit voortkomen — en alles is terug te zoeken."
        actions={
          <NewMeetingButton
            festivalId={festivalId}
            years={years.map((y) => ({ id: y.id, year: y.year }))}
            defaultYearId={years[0]?.id}
          />
        }
      />

      <form action={`/festivals/${festivalId}/zoeken`} className="relative">
        <Search className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input
          name="q"
          placeholder="Doorzoek alle notulen, besluiten, taken en leveranciers…"
          className="h-10 pl-9"
        />
        <Button type="submit" className="sr-only">
          Zoeken
        </Button>
      </form>

      {meetings.length === 0 && (
        <EmptyState>
          Nog geen vergaderingen. Maak je eerste vergadering aan om notulen en besluiten vast te leggen.
        </EmptyState>
      )}

      {upcoming.length > 0 && (
        <section className="flex flex-col gap-3">
          <h2 className="text-lg font-medium">Gepland</h2>
          <MeetingList festivalId={festivalId} meetings={upcoming} />
        </section>
      )}

      {past.length > 0 && (
        <section className="flex flex-col gap-3">
          <h2 className="text-lg font-medium">Eerdere vergaderingen</h2>
          <MeetingList festivalId={festivalId} meetings={past} />
        </section>
      )}
    </div>
  );
}

type MeetingRow = Prisma.MeetingGetPayload<{ include: typeof meetingInclude }>;

function MeetingList({ festivalId, meetings }: { festivalId: string; meetings: MeetingRow[] }) {
  return (
    <div className="flex flex-col divide-y divide-border/60 overflow-hidden rounded-xl border border-border/60 bg-card">
      {meetings.map((meeting) => (
        <Link
          key={meeting.id}
          href={`/festivals/${festivalId}/vergaderingen/${meeting.id}`}
          className="group flex flex-col gap-2 px-4 py-3.5 transition-colors hover:bg-muted/50"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-3">
              <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-accent text-accent-foreground">
                <CalendarClock className="size-4" />
              </div>
              <div className="min-w-0">
                <p className="truncate text-sm font-medium">{meeting.title}</p>
                <p className="text-xs text-muted-foreground">
                  {formatDate(meeting.date)} · {formatTime(meeting.date)}
                  {meeting.status === "planned" && ` · ${relativeDays(meeting.date)}`}
                </p>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              {meeting.festivalYear && <Badge variant="outline">{meeting.festivalYear.year}</Badge>}
              {meeting.location && (
                <span className="inline-flex items-center gap-1">
                  <MapPin className="size-3" />
                  {meeting.location}
                </span>
              )}
              <span className="inline-flex items-center gap-1" title="Aanwezigen">
                <Users className="size-3" />
                {meeting.attendees.length}
              </span>
              <span className="inline-flex items-center gap-1" title="Besluiten">
                <Gavel className="size-3" />
                {meeting._count.decisions}
              </span>
              <span className="inline-flex items-center gap-1" title="Nieuwe taken">
                <CheckSquare className="size-3" />
                {meeting._count.createdTasks}
              </span>
            </div>
          </div>
          {meeting.notes && (
            <p className="line-clamp-2 pl-12 text-xs text-muted-foreground">{meeting.notes}</p>
          )}
        </Link>
      ))}
    </div>
  );
}
