"use server";

import { z } from "zod";
import { revalidatePath } from "next/cache";
import { prisma } from "@/lib/prisma";
import { assertFestivalAccess } from "@/lib/festivals/access";
import { parseDateInput } from "@/lib/format";
import { SETTABLE_STATUSES, isTaskStatus, type TaskStatus } from "@/lib/tasks/constants";

const taskInputSchema = z.object({
  title: z.string().trim().min(1).max(300),
  description: z.string().max(10_000).optional().default(""),
  categoryId: z.string().nullable().optional(),
  assigneeId: z.string().nullable().optional(),
  dueDate: z.string().nullable().optional(),
  festivalYearId: z.string().nullable().optional(),
  sourceMeetingId: z.string().nullable().optional(),
});

export type TaskInput = z.input<typeof taskInputSchema>;

function refresh(festivalId: string) {
  revalidatePath(`/festivals/${festivalId}`, "layout");
}

// Category / assignee / meeting references must belong to the same festival.
async function validateReferences(
  festivalId: string,
  refs: {
    categoryId?: string | null;
    assigneeId?: string | null;
    sourceMeetingId?: string | null;
    festivalYearId?: string | null;
  }
) {
  const [category, assignee, meeting, year] = await Promise.all([
    refs.categoryId
      ? prisma.taskCategory.findFirst({ where: { id: refs.categoryId, festivalId } })
      : null,
    refs.assigneeId
      ? prisma.festivalMember.findFirst({ where: { id: refs.assigneeId, festivalId } })
      : null,
    refs.sourceMeetingId
      ? prisma.meeting.findFirst({ where: { id: refs.sourceMeetingId, festivalId } })
      : null,
    refs.festivalYearId
      ? prisma.festivalYear.findFirst({ where: { id: refs.festivalYearId, festivalId } })
      : null,
  ]);
  return {
    categoryId: category?.id ?? null,
    assigneeId: assignee?.id ?? null,
    sourceMeetingId: meeting?.id ?? null,
    festivalYearId: year?.id ?? null,
  };
}

async function loadTask(taskId: string) {
  const task = await prisma.task.findUnique({ where: { id: taskId } });
  if (!task) throw new Error("Not found");
  await assertFestivalAccess(task.festivalId);
  return task;
}

export async function createTaskAction(festivalId: string, input: TaskInput) {
  await assertFestivalAccess(festivalId);
  const data = taskInputSchema.parse(input);
  const refs = await validateReferences(festivalId, data);

  const task = await prisma.task.create({
    data: {
      festivalId,
      title: data.title,
      description: data.description,
      dueDate: parseDateInput(data.dueDate),
      ...refs,
    },
  });
  refresh(festivalId);
  return { id: task.id };
}

export async function updateTaskAction(taskId: string, input: TaskInput) {
  const task = await loadTask(taskId);
  const data = taskInputSchema.parse(input);
  const refs = await validateReferences(task.festivalId, {
    categoryId: data.categoryId,
    assigneeId: data.assigneeId,
    festivalYearId: data.festivalYearId ?? task.festivalYearId,
  });

  await prisma.task.update({
    where: { id: taskId },
    data: {
      title: data.title,
      description: data.description,
      dueDate: parseDateInput(data.dueDate),
      categoryId: refs.categoryId,
      assigneeId: refs.assigneeId,
      festivalYearId: refs.festivalYearId,
    },
  });
  refresh(task.festivalId);
}

// Anyone can move a task between the working statuses. Finishing it for
// good ("done") is reserved for the meeting (completeTaskInMeetingAction).
export async function setTaskStatusAction(taskId: string, status: TaskStatus) {
  const task = await loadTask(taskId);
  if (!isTaskStatus(status) || !SETTABLE_STATUSES.includes(status)) {
    throw new Error("Invalid status");
  }
  await prisma.task.update({
    where: { id: taskId },
    data: {
      status,
      // Moving a finished task back reopens it.
      completedMeetingId: null,
      completedAt: null,
    },
  });
  refresh(task.festivalId);
}

export async function completeTaskInMeetingAction(taskId: string, meetingId: string) {
  const task = await loadTask(taskId);
  const meeting = await prisma.meeting.findFirst({
    where: { id: meetingId, festivalId: task.festivalId },
  });
  if (!meeting) throw new Error("Not found");

  await prisma.task.update({
    where: { id: taskId },
    data: {
      status: "done",
      completedMeetingId: meeting.id,
      completedAt: new Date(),
    },
  });
  refresh(task.festivalId);
}

export async function reopenTaskAction(taskId: string) {
  const task = await loadTask(taskId);
  await prisma.task.update({
    where: { id: taskId },
    data: { status: "open", completedMeetingId: null, completedAt: null },
  });
  refresh(task.festivalId);
}

export async function deleteTaskAction(taskId: string) {
  const task = await loadTask(taskId);
  await prisma.task.delete({ where: { id: taskId } });
  refresh(task.festivalId);
}
