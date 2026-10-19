import { Banknote, CheckCircle2, Music } from "lucide-react";
import { prisma } from "@/lib/prisma";
import { requireFestivalYearPage } from "@/lib/festivals/access";
import { PageHeader } from "@/components/common/PageHeader";
import { StatCard } from "@/components/dashboard/StatCard";
import { ProgrammeBoard } from "@/components/programme/ProgrammeBoard";
import { COMMITTED_ACT_STATUSES } from "@/lib/programme/constants";
import { toActDTO, toStageDTO } from "@/lib/programme/dto";
import { emptySchedule, isFestivalSchedule } from "@/lib/schedule/types";
import { formatEuro } from "@/lib/format";

export default async function ProgrammePage({
  params,
}: {
  params: Promise<{ festivalId: string; year: string }>;
}) {
  const { festivalId, year } = await params;
  const { festivalYear, festival } = await requireFestivalYearPage(festivalId, year);

  const [stages, acts, previousYear] = await Promise.all([
    prisma.stage.findMany({ where: { festivalYearId: festivalYear.id }, orderBy: { sortOrder: "asc" } }),
    prisma.act.findMany({ where: { festivalYearId: festivalYear.id }, orderBy: { createdAt: "asc" } }),
    prisma.festivalYear.findFirst({
      where: { festivalId, year: { lt: festivalYear.year }, acts: { some: {} } },
      orderBy: { year: "desc" },
    }),
  ]);

  const schedule = isFestivalSchedule(festivalYear.schedule) ? festivalYear.schedule : emptySchedule();
  const eventDays = [...new Set(schedule.eventDays.map((d) => d.date).filter(Boolean))].sort();

  const active = acts.filter((a) => a.status !== "declined");
  const confirmed = acts.filter((a) => COMMITTED_ACT_STATUSES.includes(a.status as never));
  const fees = confirmed.reduce((sum, a) => sum + (a.feeCents ?? 0), 0);

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-6 p-6 md:p-8">
      <PageHeader
        eyebrow={`${festival.name} ${festivalYear.year}`}
        title="Programma & artiesten"
        description="De line-up per dag en podium — van eerste idee tot gecontracteerd."
        back={{ href: `/festivals/${festivalId}/${year}`, label: `${festival.name} ${festivalYear.year}` }}
      />

      <div className="grid gap-4 sm:grid-cols-3">
        <StatCard label="Acts in het programma" value={active.length} icon={Music} />
        <StatCard
          label="Bevestigd of gecontracteerd"
          value={confirmed.length}
          icon={CheckCircle2}
          tone={confirmed.length > 0 ? "success" : "default"}
        />
        <StatCard label="Gages (bevestigd, excl. btw)" value={formatEuro(fees)} icon={Banknote} />
      </div>

      <ProgrammeBoard
        festivalYearId={festivalYear.id}
        stages={stages.map(toStageDTO)}
        acts={acts.map(toActDTO)}
        eventDays={eventDays}
        copyFrom={previousYear ? { id: previousYear.id, year: previousYear.year } : null}
      />
    </div>
  );
}
