import { prisma } from "@/lib/prisma";
import { requireFestivalYearPage } from "@/lib/festivals/access";
import { PageHeader } from "@/components/common/PageHeader";
import { RunOfShow, type RunDay } from "@/components/runofshow/RunOfShow";
import { toRunItemDTO } from "@/lib/programme/dto";
import { toMemberDTO } from "@/lib/tasks/dto";
import { emptySchedule, isFestivalSchedule, type FestivalSchedule } from "@/lib/schedule/types";
import { toDateInput } from "@/lib/format";

const LABELS: Record<keyof FestivalSchedule, string> = {
  eventDays: "Evenement",
  buildupDays: "Opbouw",
  breakdownDays: "Afbouw",
  soundcheck: "Soundcheck",
};

export default async function RunOfShowPage({
  params,
}: {
  params: Promise<{ festivalId: string; year: string }>;
}) {
  const { festivalId, year } = await params;
  const { festivalYear, festival } = await requireFestivalYearPage(festivalId, year);

  const [items, members, importableCount] = await Promise.all([
    prisma.runItem.findMany({ where: { festivalYearId: festivalYear.id }, orderBy: { createdAt: "asc" } }),
    prisma.festivalMember.findMany({ where: { festivalId }, orderBy: { name: "asc" } }),
    prisma.act.count({
      where: {
        festivalYearId: festivalYear.id,
        date: { not: null },
        status: { in: ["requested", "confirmed", "contracted"] },
        runItems: { none: {} },
      },
    }),
  ]);

  // Days come from the festival schedule (build-up, event, breakdown...) plus
  // any other day that already has a run-of-show line.
  const schedule = isFestivalSchedule(festivalYear.schedule) ? festivalYear.schedule : emptySchedule();
  const labelsByDate = new Map<string, string[]>();
  for (const key of Object.keys(LABELS) as (keyof FestivalSchedule)[]) {
    for (const entry of schedule[key]) {
      if (!entry.date) continue;
      const labels = labelsByDate.get(entry.date) ?? [];
      if (!labels.includes(LABELS[key])) labels.push(LABELS[key]);
      labelsByDate.set(entry.date, labels);
    }
  }
  for (const item of items) {
    const date = toDateInput(item.date);
    if (!labelsByDate.has(date)) labelsByDate.set(date, []);
  }
  const days: RunDay[] = [...labelsByDate.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([date, labels]) => ({ date, labels }));

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-6 p-6 md:p-8 print:p-0">
      <div className="print:hidden">
        <PageHeader
          eyebrow={`${festival.name} ${festivalYear.year}`}
          title="Draaiboek"
          description="Wat gebeurt er wanneer, per dag — van opbouw tot afbouw. Dagen komen uit je festivalgegevens."
          back={{ href: `/festivals/${festivalId}/${year}`, label: `${festival.name} ${festivalYear.year}` }}
        />
      </div>
      <RunOfShow
        festivalYearId={festivalYear.id}
        festivalName={festival.name}
        year={festivalYear.year}
        days={days}
        items={items.map(toRunItemDTO)}
        members={members.map(toMemberDTO)}
        importableCount={importableCount}
      />
    </div>
  );
}
