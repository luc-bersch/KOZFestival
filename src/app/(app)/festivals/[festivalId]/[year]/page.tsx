import { ClipboardList, Database, Landmark, Music, Receipt, ScrollText, Ticket } from "lucide-react";
import { prisma } from "@/lib/prisma";
import { requireFestivalYearPage } from "@/lib/festivals/access";
import { getFormCatalog } from "@/lib/templates/data";
import {
  getOpenTasks,
  getRecentDecisions,
  getTaskCounts,
  getUpcomingMeetings,
} from "@/lib/festivals/overview";
import { PageHeader } from "@/components/common/PageHeader";
import { ModuleCard } from "@/components/festival/ModuleCard";
import {
  OpenTasksCard,
  RecentDecisionsCard,
  UpcomingMeetingsCard,
} from "@/components/festival/widgets";
import { effectiveCents } from "@/lib/suppliers/dto";
import { parseProfile, parseYearDetails } from "@/lib/festival-data/types";
import { isFestivalSchedule } from "@/lib/schedule/types";
import { daysFromToday, formatDayMonth, formatEuro } from "@/lib/format";

export default async function EditionHubPage({
  params,
}: {
  params: Promise<{ festivalId: string; year: string }>;
}) {
  const { festivalId, year } = await params;
  const { festivalYear, festival } = await requireFestivalYearPage(festivalId, year);
  const base = `/festivals/${festivalId}/${year}`;

  const [templates, submissions, phases, quotes, acts, runItemCount, tasks, counts, meetings, decisions] =
    await Promise.all([
      getFormCatalog(festival.municipalityId),
      prisma.submission.findMany({ where: { festivalYearId: festivalYear.id } }),
      prisma.ticketPhase.findMany({ where: { festivalYearId: festivalYear.id } }),
      prisma.quote.findMany({ where: { festivalYearId: festivalYear.id } }),
      prisma.act.findMany({ where: { festivalYearId: festivalYear.id, status: { not: "declined" } } }),
      prisma.runItem.count({ where: { festivalYearId: festivalYear.id } }),
      getOpenTasks([festivalId], 6),
      getTaskCounts(festivalId),
      getUpcomingMeetings([festivalId], 3),
      getRecentDecisions(festivalId, 4),
    ]);

  // Permits
  const readyForms = templates.filter((t) =>
    submissions.some((s) => s.formTemplateId === t.id && s.status === "ready")
  ).length;

  // Festival data completeness
  const schedule = isFestivalSchedule(festivalYear.schedule) ? festivalYear.schedule : null;
  const profile = parseProfile(festival.profile);
  const details = parseYearDetails(festivalYear.details);
  const checks = [
    Boolean(schedule && schedule.eventDays.some((d) => d.date)),
    Boolean(profile.organizerName && (profile.email || profile.phone)),
    Boolean(details.locationName || details.locationAddress),
  ];
  const doneChecks = checks.filter(Boolean).length;

  // Countdown to the first event day
  const firstDay = schedule?.eventDays
    .map((d) => d.date)
    .filter(Boolean)
    .sort()[0];
  const daysToGo = firstDay ? daysFromToday(`${firstDay}T00:00:00.000Z`) : null;

  const confirmedActs = acts.filter((a) => a.status === "confirmed" || a.status === "contracted").length;

  const runDays = new Set(
    [...(schedule?.eventDays ?? []), ...(schedule?.buildupDays ?? []), ...(schedule?.breakdownDays ?? [])]
      .map((d) => d.date)
      .filter(Boolean)
  ).size;

  // Tickets & costs
  const sold = phases.reduce((s, p) => s + p.sold, 0);
  const capacity = phases.reduce((s, p) => s + (p.quantity ?? 0), 0);
  const committed = quotes
    .filter((q) => q.status === "accepted")
    .reduce((s, q) => s + effectiveCents(q), 0);

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-8 p-6 md:p-8">
      <PageHeader
        eyebrow={festival.name}
        title={`Editie ${festivalYear.year}`}
        back={{ href: `/festivals/${festivalId}`, label: festival.name }}
        description={
          <span className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <span className="inline-flex items-center gap-1.5">
              <Landmark className="size-4" />
              {festival.municipality.name}
            </span>
            {daysToGo !== null && (
              <span className="font-medium text-foreground">
                {daysToGo > 0
                  ? `Nog ${daysToGo} ${daysToGo === 1 ? "dag" : "dagen"} te gaan`
                  : daysToGo === 0
                    ? "Het is vandaag! 🎉"
                    : "Afgelopen"}
                {firstDay && (
                  <span className="font-normal text-muted-foreground">
                    {" "}
                    · {formatDayMonth(`${firstDay}T00:00:00.000Z`)}
                  </span>
                )}
              </span>
            )}
          </span>
        }
      />

      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <ModuleCard
          href={`${base}/gegevens`}
          icon={Database}
          title="Festivalgegevens"
          summary={
            doneChecks === checks.length
              ? "Datums, organisator en locatie staan klaar."
              : "Datums, organisator en locatie invullen."
          }
          progress={(doneChecks / checks.length) * 100}
          meta={`${doneChecks}/${checks.length} onderdelen ingevuld`}
        />
        <ModuleCard
          href={`${base}/programma`}
          icon={Music}
          title="Programma & artiesten"
          summary={
            acts.length === 0
              ? "Nog geen acts."
              : `${acts.length} ${acts.length === 1 ? "act" : "acts"}, ${confirmedActs} bevestigd.`
          }
          progress={acts.length > 0 ? (confirmedActs / acts.length) * 100 : undefined}
        />
        <ModuleCard
          href={`${base}/draaiboek`}
          icon={ScrollText}
          title="Draaiboek"
          summary={
            runItemCount === 0
              ? "Nog geen draaiboek."
              : `${runItemCount} ${runItemCount === 1 ? "onderdeel" : "onderdelen"} in ${runDays} ${runDays === 1 ? "dag" : "dagen"}.`
          }
        />
        <ModuleCard
          href={`${base}/tickets`}
          icon={Ticket}
          title="Tickets"
          summary={
            phases.length === 0
              ? "Nog geen ticketfases."
              : `${sold}${capacity ? ` van ${capacity}` : ""} verkocht in ${phases.length} ${phases.length === 1 ? "fase" : "fases"}.`
          }
          progress={capacity > 0 ? Math.min(100, (sold / capacity) * 100) : undefined}
        />
        <ModuleCard
          href={`${base}/kosten`}
          icon={Receipt}
          title="Offertes & kosten"
          summary={
            quotes.length === 0
              ? "Nog geen offertes."
              : `${formatEuro(committed)} akkoord, ${quotes.length} ${quotes.length === 1 ? "offerte" : "offertes"}.`
          }
        />
        <ModuleCard
          href={`${base}/vergunningen`}
          icon={ClipboardList}
          title="Vergunningen"
          summary={
            templates.length === 0
              ? "Geen formulieren bekend."
              : `${readyForms} van ${templates.length} formulieren gereed.`
          }
          progress={templates.length > 0 ? (readyForms / templates.length) * 100 : undefined}
          meta={`Aanvragen bij ${festival.municipality.name}`}
        />
      </section>

      <section className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <OpenTasksCard festivalId={festivalId} tasks={tasks} total={counts.open} />
        <div className="flex flex-col gap-6">
          <UpcomingMeetingsCard festivalId={festivalId} meetings={meetings} />
          <RecentDecisionsCard festivalId={festivalId} decisions={decisions} />
        </div>
      </section>
    </div>
  );
}
