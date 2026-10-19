"use server";

import { z } from "zod";
import { revalidatePath } from "next/cache";
import { prisma } from "@/lib/prisma";
import { assertFestivalAccess } from "@/lib/festivals/access";
import { euroToCents, parseDateInput } from "@/lib/format";
import { ACT_STATUSES, isActStatus, isValidTime } from "@/lib/programme/constants";

function refresh(festivalId: string) {
  revalidatePath(`/festivals/${festivalId}`, "layout");
}

async function loadYear(festivalYearId: string) {
  const festivalYear = await prisma.festivalYear.findUnique({ where: { id: festivalYearId } });
  if (!festivalYear) throw new Error("Not found");
  await assertFestivalAccess(festivalYear.festivalId);
  return festivalYear;
}

async function loadAct(actId: string) {
  const act = await prisma.act.findUnique({ where: { id: actId }, include: { festivalYear: true } });
  if (!act) throw new Error("Not found");
  await assertFestivalAccess(act.festivalYear.festivalId);
  return act;
}

// --- Stages -----------------------------------------------------------------

export type ProgrammeResult = { error: string } | { ok: true };

export async function addStageAction(festivalYearId: string, name: string): Promise<ProgrammeResult> {
  const festivalYear = await loadYear(festivalYearId);
  const trimmed = name.trim().slice(0, 100);
  if (!trimmed) return { error: "Geef het podium een naam." };
  const exists = await prisma.stage.findFirst({ where: { festivalYearId, name: trimmed } });
  if (exists) return { error: "Dit podium bestaat al." };
  const count = await prisma.stage.count({ where: { festivalYearId } });
  await prisma.stage.create({ data: { festivalYearId, name: trimmed, sortOrder: count } });
  refresh(festivalYear.festivalId);
  return { ok: true };
}

export async function renameStageAction(stageId: string, name: string): Promise<ProgrammeResult> {
  const stage = await prisma.stage.findUnique({ where: { id: stageId }, include: { festivalYear: true } });
  if (!stage) throw new Error("Not found");
  await assertFestivalAccess(stage.festivalYear.festivalId);
  const trimmed = name.trim().slice(0, 100);
  if (!trimmed) return { error: "Geef het podium een naam." };
  const clash = await prisma.stage.findFirst({
    where: { festivalYearId: stage.festivalYearId, name: trimmed, id: { not: stageId } },
  });
  if (clash) return { error: "Dit podium bestaat al." };
  await prisma.stage.update({ where: { id: stageId }, data: { name: trimmed } });
  refresh(stage.festivalYear.festivalId);
  return { ok: true };
}

export async function deleteStageAction(stageId: string) {
  const stage = await prisma.stage.findUnique({ where: { id: stageId }, include: { festivalYear: true } });
  if (!stage) throw new Error("Not found");
  await assertFestivalAccess(stage.festivalYear.festivalId);
  await prisma.stage.delete({ where: { id: stageId } });
  refresh(stage.festivalYear.festivalId);
}

// --- Acts -------------------------------------------------------------------

const actSchema = z.object({
  name: z.string().trim().min(1).max(200),
  stageId: z.string().nullable().optional(),
  date: z.string().nullable().optional(),
  startTime: z.string().refine(isValidTime).optional().default(""),
  endTime: z.string().refine(isValidTime).optional().default(""),
  status: z.enum(ACT_STATUSES),
  fee: z.string().max(40).optional().default(""),
  contactName: z.string().trim().max(200).optional().default(""),
  email: z.string().trim().max(200).optional().default(""),
  phone: z.string().trim().max(100).optional().default(""),
  notes: z.string().max(20_000).optional().default(""),
});

export type ActInput = z.input<typeof actSchema>;

export async function saveActAction(
  festivalYearId: string,
  actId: string | null,
  input: ActInput
): Promise<ProgrammeResult> {
  const festivalYear = await loadYear(festivalYearId);
  const parsed = actSchema.safeParse(input);
  if (!parsed.success) return { error: "Controleer de naam en de tijden (uu:mm)." };
  const data = parsed.data;

  const stage = data.stageId
    ? await prisma.stage.findFirst({ where: { id: data.stageId, festivalYearId } })
    : null;

  const fields = {
    name: data.name,
    stageId: stage?.id ?? null,
    date: parseDateInput(data.date),
    startTime: data.startTime,
    endTime: data.endTime,
    status: data.status,
    feeCents: data.fee.trim() ? euroToCents(data.fee) : null,
    contactName: data.contactName,
    email: data.email,
    phone: data.phone,
    notes: data.notes,
  };

  if (actId) {
    const existing = await prisma.act.findFirst({ where: { id: actId, festivalYearId } });
    if (!existing) return { error: "Act niet gevonden." };
    await prisma.act.update({ where: { id: actId }, data: fields });
  } else {
    await prisma.act.create({ data: { festivalYearId, ...fields } });
  }
  refresh(festivalYear.festivalId);
  return { ok: true };
}

export async function setActStatusAction(actId: string, status: string) {
  const act = await loadAct(actId);
  if (!isActStatus(status)) throw new Error("Invalid status");
  await prisma.act.update({ where: { id: actId }, data: { status } });
  refresh(act.festivalYear.festivalId);
}

export async function deleteActAction(actId: string) {
  const act = await loadAct(actId);
  await prisma.act.delete({ where: { id: actId } });
  refresh(act.festivalYear.festivalId);
}

// Starts a new edition's programme from last year's acts: same names and
// contact details as "idea" (no day, time or fee yet), and the same stages.
export async function copyActsFromYearAction(festivalYearId: string, fromYearId: string) {
  const target = await loadYear(festivalYearId);
  const source = await prisma.festivalYear.findFirst({
    where: { id: fromYearId, festivalId: target.festivalId },
    include: { acts: { include: { stage: true } }, stages: { orderBy: { sortOrder: "asc" } } },
  });
  if (!source) throw new Error("Not found");

  const stageIds = new Map<string, string>();
  for (const stage of source.stages) {
    const existing = await prisma.stage.findFirst({
      where: { festivalYearId, name: stage.name },
    });
    const created =
      existing ??
      (await prisma.stage.create({
        data: { festivalYearId, name: stage.name, sortOrder: stage.sortOrder },
      }));
    stageIds.set(stage.id, created.id);
  }

  await prisma.act.createMany({
    data: source.acts
      .filter((act) => act.status !== "declined")
      .map((act) => ({
        festivalYearId,
        name: act.name,
        stageId: act.stageId ? (stageIds.get(act.stageId) ?? null) : null,
        status: "idea",
        contactName: act.contactName,
        email: act.email,
        phone: act.phone,
        notes: act.notes,
      })),
  });
  refresh(target.festivalId);
}
