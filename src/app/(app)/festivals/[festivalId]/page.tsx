import Link from "next/link";
import {
  AlertTriangle,
  ArrowRight,
  CalendarClock,
  CalendarRange,
  Landmark,
  ListChecks,
  PartyPopper,
  Search,
  Users,
} from "lucide-react";
import { prisma } from "@/lib/prisma";
import { requireFestivalPage } from "@/lib/festivals/access";
import { getFormCatalog } from "@/lib/templates/data";
import {
  getOpenTasks,
  getRecentDecisions,
  getTaskCounts,
  getUpcomingMeetings,
} from "@/lib/festivals/overview";
import { AddFestivalYearForm } from "@/components/AddFestivalYearForm";
import { PageHeader } from "@/components/common/PageHeader";
import { StatCard } from "@/components/dashboard/StatCard";
import {
  OpenTasksCard,
  RecentDecisionsCard,
  UpcomingMeetingsCard,
} from "@/components/festival/widgets";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { LinkButton } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { isFestivalSchedule } from "@/lib/schedule/types";
import { daysFromToday, formatDayMonth } from "@/lib/format";

export default async function FestivalPage({
  params,
}: {
  params: Promise<{ festivalId: string }>;
}) {
  const { festivalId } = await params;
  const { festival } = await requireFestivalPage(festivalId);

  const [years, templates, tasks, counts, meetings, decisions] = await Promise.all([
    prisma.festivalYear.findMany({
      where: { festivalId },
      orderBy: { year: "desc" },
      include: { submissions: true },
    }),
    getFormCatalog(festival.municipalityId),
    getOpenTasks([festivalId], 6),
    getTaskCounts(festivalId),
    getUpcomingMeetings([festivalId], 3),
    getRecentDecisions(festivalId, 4),
  ]);

  const base = `/festivals/${festivalId}`;

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-8 p-6 md:p-8">
      <PageHeader
        eyebrow="Festival"
        title={
          <span className="flex items-center gap-3">
            <span className="flex size-11 items-center justify-center rounded-xl bg-accent text-accent-foreground">
              <PartyPopper className="size-5" />
            </span>
            {festival.name}
          </span>
        }
        description={
          <span className="flex items-center gap-1.5">
            <Landmark className="size-4" />
            {festival.municipality.name}
          </span>
        }
        back={{ href: "/dashboard", label: "Dashboard" }}
        actions={
          <>
            <LinkButton href={`${base}/zoeken`} variant="outline">
              <Search />
              Zoeken
            </LinkButton>
            <LinkButton href={`${base}/instellingen`} variant="outline">
              <Users />
              Team
            </LinkButton>
          </>
        }
      />

      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Openstaande taken" value={counts.open} icon={ListChecks} />
        <StatCard
          label="Te bespreken"
          value={counts.review}
          icon={CalendarClock}
          tone={counts.review > 0 ? "warning" : "success"}
        />
        <StatCard
          label="Over de deadline"
          value={counts.overdue}
          icon={AlertTriangle}
          tone={counts.overdue > 0 ? "warning" : "success"}
        />
        <StatCard label="Geplande vergaderingen" value={meetings.length} icon={CalendarClock} />
      </section>

      <section className="flex flex-col gap-3">
        <h2 className="text-lg font-medium">Edities</h2>
        {years.length === 0 ? (
          <p className="text-sm text-muted-foreground">Nog geen edities.</p>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {years.map((year) => {
              const ready = templates.filter((t) =>
                year.submissions.some((s) => s.formTemplateId === t.id && s.status === "ready")
              ).length;
              const schedule = isFestivalSchedule(year.schedule) ? year.schedule : null;
              const firstDay = schedule?.eventDays
                .map((d) => d.date)
                .filter(Boolean)
                .sort()[0];
              const daysToGo = firstDay ? daysFromToday(`${firstDay}T00:00:00.000Z`) : null;
              return (
                <Link key={year.id} href={`${base}/${year.year}`}>
                  <Card className="h-full border-border/60 transition-all hover:border-primary/40 hover:shadow-md">
                    <CardHeader>
                      <CardTitle className="flex items-center justify-between text-base">
                        <span className="flex items-center gap-2">
                          <CalendarRange className="size-4 text-primary" />
                          {year.year}
                        </span>
                        <ArrowRight className="size-4 text-muted-foreground" />
                      </CardTitle>
                      {firstDay && (
                        <p className="text-xs text-muted-foreground">
                          {formatDayMonth(`${firstDay}T00:00:00.000Z`)}
                          {daysToGo !== null && daysToGo > 0 && ` · over ${daysToGo} dagen`}
                          {daysToGo === 0 && " · vandaag"}
                        </p>
                      )}
                    </CardHeader>
                    <CardContent className="flex flex-col gap-1.5">
                      <div className="flex items-center justify-between text-sm text-muted-foreground">
                        <span>Vergunningen</span>
                        <span className="text-xs">
                          {templates.length > 0 ? `${ready}/${templates.length} gereed` : "–"}
                        </span>
                      </div>
                      <Progress
                        value={templates.length > 0 ? (ready / templates.length) * 100 : 0}
                        className="h-1.5"
                      />
                    </CardContent>
                  </Card>
                </Link>
              );
            })}
          </div>
        )}
      </section>

      <section className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <OpenTasksCard festivalId={festivalId} tasks={tasks} total={counts.open} />
        <div className="flex flex-col gap-6">
          <UpcomingMeetingsCard festivalId={festivalId} meetings={meetings} />
          <RecentDecisionsCard festivalId={festivalId} decisions={decisions} />
        </div>
      </section>

      <Card className="border-border/60">
        <CardHeader>
          <CardTitle className="text-base">Jaar toevoegen</CardTitle>
        </CardHeader>
        <CardContent>
          <AddFestivalYearForm festivalId={festival.id} />
        </CardContent>
      </Card>
    </div>
  );
}
