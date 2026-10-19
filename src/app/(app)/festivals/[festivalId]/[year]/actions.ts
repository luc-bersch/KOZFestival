"use server";

import { auth } from "@/lib/auth";
import { prisma } from "@/lib/prisma";
import { festivalAccessWhere } from "@/lib/festivals/access";
import { revalidatePath } from "next/cache";
import { parseYearDetails, type YearDetails } from "@/lib/festival-data/types";
import type { FestivalSchedule } from "@/lib/schedule/types";

export async function saveFestivalScheduleAction(
  festivalYearId: string,
  schedule: FestivalSchedule
) {
  const session = await auth();
  if (!session?.user) {
    throw new Error("Unauthorized");
  }

  const festivalYear = await prisma.festivalYear.findFirst({
    where: { id: festivalYearId, festival: festivalAccessWhere(session.user.id) },
  });

  if (!festivalYear) {
    throw new Error("Not found");
  }

  await prisma.festivalYear.update({
    where: { id: festivalYearId },
    data: { schedule: schedule as unknown as object },
  });
}

export async function saveYearDetailsAction(festivalYearId: string, details: YearDetails) {
  const session = await auth();
  if (!session?.user) {
    throw new Error("Unauthorized");
  }

  const festivalYear = await prisma.festivalYear.findFirst({
    where: { id: festivalYearId, festival: festivalAccessWhere(session.user.id) },
  });
  if (!festivalYear) {
    throw new Error("Not found");
  }

  // Only keep the known keys, as trimmed strings.
  const clean = parseYearDetails(details);
  for (const key of Object.keys(clean) as (keyof YearDetails)[]) {
    clean[key] = clean[key].trim().slice(0, 20_000);
  }

  await prisma.festivalYear.update({
    where: { id: festivalYearId },
    data: { details: clean as unknown as object },
  });
  revalidatePath(`/festivals/${festivalYear.festivalId}`, "layout");
}
