"use server";

import { z } from "zod";
import { redirect } from "next/navigation";
import { revalidatePath } from "next/cache";
import { parseProfile, type FestivalProfile } from "@/lib/festival-data/types";
import { auth } from "@/lib/auth";
import { prisma } from "@/lib/prisma";
import { festivalAccessWhere } from "@/lib/festivals/access";

const addYearSchema = z.object({
  festivalId: z.string().min(1),
  year: z.coerce.number().int().min(2000).max(2100),
});

export type AddYearState = { error: string } | null;

export async function addFestivalYearAction(
  _prevState: AddYearState,
  formData: FormData
): Promise<AddYearState> {
  const session = await auth();
  if (!session?.user) {
    redirect("/login");
  }

  const parsed = addYearSchema.safeParse({
    festivalId: formData.get("festivalId"),
    year: formData.get("year"),
  });
  if (!parsed.success) {
    return { error: "invalidInput" };
  }

  const festival = await prisma.festival.findFirst({
    where: { id: parsed.data.festivalId, ...festivalAccessWhere(session.user.id) },
  });
  if (!festival) {
    return { error: "notFound" };
  }

  const existing = await prisma.festivalYear.findUnique({
    where: { festivalId_year: { festivalId: festival.id, year: parsed.data.year } },
  });
  if (existing) {
    redirect(`/festivals/${festival.id}/${parsed.data.year}`);
  }

  await prisma.festivalYear.create({
    data: { festivalId: festival.id, year: parsed.data.year },
  });

  redirect(`/festivals/${festival.id}/${parsed.data.year}`);
}

export async function saveFestivalProfileAction(festivalId: string, profile: FestivalProfile) {
  const session = await auth();
  if (!session?.user) {
    throw new Error("Unauthorized");
  }

  const festival = await prisma.festival.findFirst({
    where: { id: festivalId, ...festivalAccessWhere(session.user.id) },
  });
  if (!festival) {
    throw new Error("Not found");
  }

  const clean = parseProfile(profile);
  for (const key of Object.keys(clean) as (keyof FestivalProfile)[]) {
    clean[key] = clean[key].trim().slice(0, 1000);
  }

  await prisma.festival.update({
    where: { id: festivalId },
    data: { profile: clean as unknown as object },
  });
  revalidatePath(`/festivals/${festivalId}`, "layout");
}
