"use server";

import { z } from "zod";
import { revalidatePath } from "next/cache";
import { prisma } from "@/lib/prisma";
import { assertFestivalAccess } from "@/lib/festivals/access";
import { parseDateTimeInput } from "@/lib/format";

function refresh(festivalId: string) {
  revalidatePath(`/festivals/${festivalId}`, "layout");
}

async function loadMeeting(meetingId: string) {
  const meeting = await prisma.meeting.findUnique({ where: { id: meetingId } });
  if (!meeting) throw new Error("Not found");
  await assertFestivalAccess(meeting.festivalId);
  return meeting;
}

const createSchema = z.object({
  title: z.string().trim().min(1).max(300),
  date: z.string().min(1),
  location: z.string().trim().max(300).optional().default(""),
  festivalYearId: z.string().nullable().optional(),
});

export async function createMeetingAction(
  festivalId: string,
  input: z.input<typeof createSchema>
) {
  await assertFestivalAccess(festivalId);
  const data = createSchema.parse(input);
  const date = parseDateTimeInput(data.date);
  if (!date) throw new Error("Invalid date");

  const year = data.festivalYearId
    ? await prisma.festivalYear.findFirst({ where: { id: data.festivalYearId, festivalId } })
    : null;
  const members = await prisma.festivalMember.findMany({ where: { festivalId } });

  // Handy default: everyone on the team is expected; untick whoever is absent.
  const meeting = await prisma.meeting.create({
    data: {
      festivalId,
      festivalYearId: year?.id ?? null,
      title: data.title,
      date,
      location: data.location,
      attendees: { create: members.map((m) => ({ memberId: m.id, present: true })) },
    },
  });
  refresh(festivalId);
  return { id: meeting.id };
}

const detailsSchema = z.object({
  title: z.string().trim().min(1).max(300),
  date: z.string().min(1),
  location: z.string().trim().max(300).optional().default(""),
  festivalYearId: z.string().nullable().optional(),
  status: z.enum(["planned", "held"]),
});

export async function updateMeetingDetailsAction(
  meetingId: string,
  input: z.input<typeof detailsSchema>
) {
  const meeting = await loadMeeting(meetingId);
  const data = detailsSchema.parse(input);
  const date = parseDateTimeInput(data.date);
  if (!date) throw new Error("Invalid date");

  const year = data.festivalYearId
    ? await prisma.festivalYear.findFirst({
        where: { id: data.festivalYearId, festivalId: meeting.festivalId },
      })
    : null;

  await prisma.meeting.update({
    where: { id: meetingId },
    data: {
      title: data.title,
      date,
      location: data.location,
      festivalYearId: year?.id ?? null,
      status: data.status,
    },
  });
  refresh(meeting.festivalId);
}

// Autosaved while typing, so it intentionally skips revalidation: the
// editor already holds the latest text, and other pages fetch fresh data.
export async function saveMeetingTextAction(
  meetingId: string,
  text: { agenda: string; notes: string }
) {
  await loadMeeting(meetingId);
  await prisma.meeting.update({
    where: { id: meetingId },
    data: { agenda: text.agenda.slice(0, 200_000), notes: text.notes.slice(0, 200_000) },
  });
}

export async function setAttendeeAction(meetingId: string, memberId: string, present: boolean) {
  const meeting = await loadMeeting(meetingId);
  const member = await prisma.festivalMember.findFirst({
    where: { id: memberId, festivalId: meeting.festivalId },
  });
  if (!member) throw new Error("Not found");

  await prisma.meetingAttendee.upsert({
    where: { meetingId_memberId: { meetingId, memberId } },
    update: { present },
    create: { meetingId, memberId, present },
  });
  refresh(meeting.festivalId);
}

export async function addDecisionAction(meetingId: string, text: string) {
  const meeting = await loadMeeting(meetingId);
  const trimmed = text.trim();
  if (!trimmed) return;
  const count = await prisma.decision.count({ where: { meetingId } });
  await prisma.decision.create({
    data: { meetingId, text: trimmed.slice(0, 5000), sortOrder: count },
  });
  refresh(meeting.festivalId);
}

export async function updateDecisionAction(decisionId: string, text: string) {
  const decision = await prisma.decision.findUnique({
    where: { id: decisionId },
    include: { meeting: true },
  });
  if (!decision) throw new Error("Not found");
  await assertFestivalAccess(decision.meeting.festivalId);
  const trimmed = text.trim();
  if (!trimmed) return;
  await prisma.decision.update({ where: { id: decisionId }, data: { text: trimmed.slice(0, 5000) } });
  refresh(decision.meeting.festivalId);
}

export async function deleteDecisionAction(decisionId: string) {
  const decision = await prisma.decision.findUnique({
    where: { id: decisionId },
    include: { meeting: true },
  });
  if (!decision) throw new Error("Not found");
  await assertFestivalAccess(decision.meeting.festivalId);
  await prisma.decision.delete({ where: { id: decisionId } });
  refresh(decision.meeting.festivalId);
}

export async function deleteMeetingAction(meetingId: string) {
  const meeting = await loadMeeting(meetingId);
  // Tasks that were only "done" because of this meeting go back to review.
  await prisma.task.updateMany({
    where: { completedMeetingId: meetingId },
    data: { status: "review", completedMeetingId: null, completedAt: null },
  });
  await prisma.meeting.delete({ where: { id: meetingId } });
  refresh(meeting.festivalId);
}
