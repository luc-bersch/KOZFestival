import { prisma } from "@/lib/prisma";
import { buildDataValues } from "@/lib/festival-data/mapping";
import { parseProfile, parseYearDetails } from "@/lib/festival-data/types";
import { emptySchedule, isFestivalSchedule } from "@/lib/schedule/types";

// Everything the permit module needs from the festival-wide data, for one
// festival year.
export async function loadFestivalData(festivalYearId: string) {
  const festivalYear = await prisma.festivalYear.findUniqueOrThrow({
    where: { id: festivalYearId },
    include: { festival: true },
  });

  const profile = parseProfile(festivalYear.festival.profile);
  const details = parseYearDetails(festivalYear.details);
  const schedule = isFestivalSchedule(festivalYear.schedule)
    ? festivalYear.schedule
    : emptySchedule();

  return {
    profile,
    details,
    schedule,
    values: buildDataValues({
      festivalName: festivalYear.festival.name,
      year: festivalYear.year,
      profile,
      details,
    }),
  };
}
