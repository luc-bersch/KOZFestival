import { prisma } from "@/lib/prisma";
import { todayFloating } from "@/lib/format";

// Small read helpers shared by the festival dashboard, the edition hub and
// the global dashboard.

export async function getOpenTasks(festivalIds: string[], limit?: number) {
  const tasks = await prisma.task.findMany({
    where: { festivalId: { in: festivalIds }, status: { not: "done" } },
    include: { category: true, assignee: true, festival: { select: { name: true } } },
  });
  // Due soonest first; tasks without a deadline last.
  tasks.sort((a, b) => {
    if (a.dueDate && b.dueDate) return a.dueDate.getTime() - b.dueDate.getTime();
    if (a.dueDate) return -1;
    if (b.dueDate) return 1;
    return b.createdAt.getTime() - a.createdAt.getTime();
  });
  return limit ? tasks.slice(0, limit) : tasks;
}

export async function getTaskCounts(festivalId: string) {
  const [open, review, overdue] = await Promise.all([
    prisma.task.count({ where: { festivalId, status: { not: "done" } } }),
    prisma.task.count({ where: { festivalId, status: "review" } }),
    prisma.task.count({
      where: { festivalId, status: { not: "done" }, dueDate: { lt: todayFloating() } },
    }),
  ]);
  return { open, review, overdue };
}

export async function getUpcomingMeetings(festivalIds: string[], limit = 3) {
  return prisma.meeting.findMany({
    where: { festivalId: { in: festivalIds }, status: "planned", date: { gte: todayFloating() } },
    orderBy: { date: "asc" },
    take: limit,
    include: { festival: { select: { name: true } } },
  });
}

export async function getRecentDecisions(festivalId: string, limit = 5) {
  return prisma.decision.findMany({
    where: { meeting: { festivalId } },
    orderBy: { createdAt: "desc" },
    take: limit,
    include: { meeting: { select: { id: true, title: true, date: true } } },
  });
}
