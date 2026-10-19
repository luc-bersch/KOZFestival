"use server";

import { z } from "zod";
import { revalidatePath } from "next/cache";
import { prisma } from "@/lib/prisma";
import { assertFestivalAccess } from "@/lib/festivals/access";
import { parseDateInput } from "@/lib/format";

function refresh(festivalId: string) {
  revalidatePath(`/festivals/${festivalId}`, "layout");
}

const phaseSchema = z.object({
  name: z.string().trim().min(1).max(200),
  priceCents: z.number().int().min(0).max(100_000_00),
  quantity: z.number().int().min(0).max(10_000_000).nullable().optional(),
  sold: z.number().int().min(0).max(10_000_000).optional().default(0),
  salesStart: z.string().nullable().optional(),
  salesEnd: z.string().nullable().optional(),
  notes: z.string().max(5000).optional().default(""),
});

export type TicketPhaseInput = z.input<typeof phaseSchema>;

async function loadYear(festivalYearId: string) {
  const festivalYear = await prisma.festivalYear.findUnique({ where: { id: festivalYearId } });
  if (!festivalYear) throw new Error("Not found");
  await assertFestivalAccess(festivalYear.festivalId);
  return festivalYear;
}

async function loadPhase(phaseId: string) {
  const phase = await prisma.ticketPhase.findUnique({
    where: { id: phaseId },
    include: { festivalYear: true },
  });
  if (!phase) throw new Error("Not found");
  await assertFestivalAccess(phase.festivalYear.festivalId);
  return phase;
}

export async function createTicketPhaseAction(festivalYearId: string, input: TicketPhaseInput) {
  const festivalYear = await loadYear(festivalYearId);
  const data = phaseSchema.parse(input);
  const count = await prisma.ticketPhase.count({ where: { festivalYearId } });
  await prisma.ticketPhase.create({
    data: {
      festivalYearId,
      name: data.name,
      priceCents: data.priceCents,
      quantity: data.quantity ?? null,
      sold: data.sold,
      salesStart: parseDateInput(data.salesStart),
      salesEnd: parseDateInput(data.salesEnd),
      notes: data.notes,
      sortOrder: count,
    },
  });
  refresh(festivalYear.festivalId);
}

export async function updateTicketPhaseAction(phaseId: string, input: TicketPhaseInput) {
  const phase = await loadPhase(phaseId);
  const data = phaseSchema.parse(input);
  await prisma.ticketPhase.update({
    where: { id: phaseId },
    data: {
      name: data.name,
      priceCents: data.priceCents,
      quantity: data.quantity ?? null,
      sold: data.sold,
      salesStart: parseDateInput(data.salesStart),
      salesEnd: parseDateInput(data.salesEnd),
      notes: data.notes,
    },
  });
  refresh(phase.festivalYear.festivalId);
}

// Quick update of the sold counter from the overview.
export async function setTicketsSoldAction(phaseId: string, sold: number) {
  const phase = await loadPhase(phaseId);
  const value = z.number().int().min(0).max(10_000_000).parse(sold);
  await prisma.ticketPhase.update({ where: { id: phaseId }, data: { sold: value } });
  refresh(phase.festivalYear.festivalId);
}

export async function deleteTicketPhaseAction(phaseId: string) {
  const phase = await loadPhase(phaseId);
  await prisma.ticketPhase.delete({ where: { id: phaseId } });
  refresh(phase.festivalYear.festivalId);
}

// Start a new edition from last year's structure: same phases and prices,
// sales dates shifted by the difference in years, sold counters reset.
export async function copyTicketPhasesAction(festivalYearId: string, fromYearId: string) {
  const target = await loadYear(festivalYearId);
  const source = await prisma.festivalYear.findFirst({
    where: { id: fromYearId, festivalId: target.festivalId },
    include: { ticketPhases: { orderBy: { sortOrder: "asc" } } },
  });
  if (!source) throw new Error("Not found");

  const shiftYears = target.year - source.year;
  const shift = (date: Date | null) => {
    if (!date) return null;
    const shifted = new Date(date);
    shifted.setUTCFullYear(shifted.getUTCFullYear() + shiftYears);
    return shifted;
  };

  const existing = await prisma.ticketPhase.count({ where: { festivalYearId } });
  await prisma.ticketPhase.createMany({
    data: source.ticketPhases.map((phase, index) => ({
      festivalYearId,
      name: phase.name,
      priceCents: phase.priceCents,
      quantity: phase.quantity,
      sold: 0,
      salesStart: shift(phase.salesStart),
      salesEnd: shift(phase.salesEnd),
      notes: phase.notes,
      sortOrder: existing + index,
    })),
  });
  refresh(target.festivalId);
}
