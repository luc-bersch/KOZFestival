import { requireFestivalYearPage } from "@/lib/festivals/access";
import { PageHeader } from "@/components/common/PageHeader";
import { ScheduleCard } from "@/components/schedule/ScheduleCard";
import { FestivalDataForms } from "@/components/festival-data/FestivalDataForms";
import { parseProfile, parseYearDetails } from "@/lib/festival-data/types";
import { emptySchedule, isFestivalSchedule } from "@/lib/schedule/types";

export default async function FestivalDataPage({
  params,
}: {
  params: Promise<{ festivalId: string; year: string }>;
}) {
  const { festivalId, year } = await params;
  const { festivalYear, festival } = await requireFestivalYearPage(festivalId, year);

  const schedule = isFestivalSchedule(festivalYear.schedule) ? festivalYear.schedule : emptySchedule();

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-6 p-6 md:p-8">
      <PageHeader
        eyebrow={`${festival.name} ${festivalYear.year}`}
        title="Festivalgegevens"
        description="Eén plek voor de basis: wie, waar en wanneer. Alle modules — zoals de vergunningaanvragen — gebruiken deze gegevens."
        back={{ href: `/festivals/${festivalId}/${year}`, label: `${festival.name} ${festivalYear.year}` }}
      />

      <ScheduleCard festivalYearId={festivalYear.id} initialSchedule={schedule} />

      <FestivalDataForms
        festivalId={festivalId}
        festivalYearId={festivalYear.id}
        year={festivalYear.year}
        initialProfile={parseProfile(festival.profile)}
        initialDetails={parseYearDetails(festivalYear.details)}
      />
    </div>
  );
}
