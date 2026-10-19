import type { Meeting, Task, TaskCategory, FestivalMember } from "@prisma/client";
import { isTaskStatus, type TaskStatus } from "@/lib/tasks/constants";
import { toDateInput } from "@/lib/format";

// Plain, serializable shapes handed from server pages to client components.

export interface TaskDTO {
  id: string;
  title: string;
  description: string;
  status: TaskStatus;
  categoryId: string | null;
  assigneeId: string | null;
  dueDate: string | null; // yyyy-mm-dd
  sourceMeeting: { id: string; title: string; date: string } | null;
  completedMeeting: { id: string; title: string; date: string } | null;
  completedAt: string | null;
}

export interface CategoryDTO {
  id: string;
  name: string;
  color: string;
}

export interface MemberDTO {
  id: string;
  name: string;
  email: string | null;
  role: string;
  hasAccount: boolean;
}

type TaskWithRelations = Task & {
  sourceMeeting: Pick<Meeting, "id" | "title" | "date"> | null;
  completedMeeting: Pick<Meeting, "id" | "title" | "date"> | null;
};

export const taskInclude = {
  sourceMeeting: { select: { id: true, title: true, date: true } },
  completedMeeting: { select: { id: true, title: true, date: true } },
} as const;

export function toTaskDTO(task: TaskWithRelations): TaskDTO {
  return {
    id: task.id,
    title: task.title,
    description: task.description,
    status: isTaskStatus(task.status) ? task.status : "open",
    categoryId: task.categoryId,
    assigneeId: task.assigneeId,
    dueDate: task.dueDate ? toDateInput(task.dueDate) : null,
    sourceMeeting: task.sourceMeeting
      ? {
          id: task.sourceMeeting.id,
          title: task.sourceMeeting.title,
          date: task.sourceMeeting.date.toISOString(),
        }
      : null,
    completedMeeting: task.completedMeeting
      ? {
          id: task.completedMeeting.id,
          title: task.completedMeeting.title,
          date: task.completedMeeting.date.toISOString(),
        }
      : null,
    completedAt: task.completedAt ? task.completedAt.toISOString() : null,
  };
}

export function toCategoryDTO(category: TaskCategory): CategoryDTO {
  return { id: category.id, name: category.name, color: category.color };
}

export function toMemberDTO(member: FestivalMember): MemberDTO {
  return {
    id: member.id,
    name: member.name,
    email: member.email,
    role: member.role,
    hasAccount: member.userId !== null,
  };
}
