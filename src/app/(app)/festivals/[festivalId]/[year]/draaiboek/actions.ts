"use server";

import { z } from "zod";
import { revalidatePath } from "next/cache";
import { prisma } from "@/lib/prisma";
import { assertFestivalAccess } from "@/lib/festivals/access";
import { parseDateInput } from "@/lib/format";
import { RUN_KINDS, isValidTime } from "@/lib/programme/constants";

function refresh(festivalId: string) {
  revalidatePath(`/festivals/${festivalId}`, "layout");
}

async function loadYear(festivalYearId: string) {
  const festivalYear = await prisma.festivalYear.findUnique({ where: { id: festivalYearId } });
  if (!festivalYear) throw new Error("Not found");
  await assertFestivalAccess(festivalYear.festivalId);
  return festivalYear;
}

const itemSchema = z.object({
  date: z.string().min(1),
  time: z.string().refine(isValidTime).optional().default(""),
  endTime: z.string().refine(isValidTime).optional().default(""),
  title: z.string().trim().min(1).max(300),
  description: z.string().max(10_000).optional().default(""),
  kind: z.string().refine((k) => RUN_KINDS.some((kind) => kind.value === k)),
  responsibleId: z.string().nullable().optional(),
});

export type RunItemInput = z.input<typeof itemSchema>;
export type RunResult = { error: string } | { ok: true };

export async function saveRunItemAction(
  festivalYearId: string,
  itemId: string | null,
  input: RunItemInput
): Promise<RunResult> {
  const festivalYear = await loadYear(festivalYearId);
  const parsed = itemSchema.safeParse(input);
  const date = parsed.success ? parseDateInput(parsed.data.date) : null;
  if (!parsed.success || !date) return { error: "Vul een titel, datum en geldige tijden (uu:mm) in." };
  const data = parsed.data;

  const responsible = data.responsibleId
    ? await prisma.festivalMember.findFirst({
        where: { id: data.responsibleId, festivalId: festivalYear.festivalId },
      })
    : null;

  const fields = {
    date,
    time: data.time,
    endTime: data.endTime,
    title: data.title,
    description: data.description,
    kind: data.kind,
    responsibleId: responsible?.id ?? null,
  };

  if (itemId) {
    const existing = await prisma.runItem.findFirst({ where: { id: itemId, festivalYearId } });
    if (!existing) return { error: "Onderdeel niet gevonden." };
    await prisma.runItem.update({ where: { id: itemId }, data: fields });
  } else {
    await prisma.runItem.create({ data: { festivalYearId, ...fields } });
  }
  refresh(festivalYear.festivalId);
  return { ok: true };
}

export async function deleteRunItemAction(itemId: string) {
  const item = await prisma.runItem.findUnique({ where: { id: itemId }, include: { festivalYear: true } });
  if (!item) throw new Error("Not found");
  await assertFestivalAccess(item.festivalYear.festivalId);
  await prisma.runItem.delete({ where: { id: itemId } });
  refresh(item.festivalYear.festivalId);
}

// Adds every scheduled act that isn't in the run-of-show yet as a
// "Programma" line. Declined acts and acts without a day are skipped.
export async function importProgrammeAction(festivalYearId: string) {
  const festivalYear = await loadYear(festivalYearId);
  const acts = await prisma.act.findMany({
    where: {
      festivalYearId,
      date: { not: null },
      status: { in: ["requested", "confirmed", "contracted"] },
      runItems: { none: {} },
    },
    include: { stage: true },
  });

  await prisma.runItem.createMany({
    data: acts.map((act) => ({
      festivalYearId,
      date: act.date!,
      time: act.startTime,
      endTime: act.endTime,
      title: act.name,
      description: act.stage ? act.stage.name : "",
      kind: "program",
      actId: act.id,
    })),
  });
  refresh(festivalYear.festivalId);
  return { imported: acts.length };
}
