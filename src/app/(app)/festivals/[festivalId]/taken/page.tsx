import { prisma } from "@/lib/prisma";
import { requireFestivalPage } from "@/lib/festivals/access";
import { PageHeader } from "@/components/common/PageHeader";
import { TaskBoard } from "@/components/tasks/TaskBoard";
import { taskInclude, toCategoryDTO, toMemberDTO, toTaskDTO } from "@/lib/tasks/dto";

export default async function TasksPage({
  params,
  searchParams,
}: {
  params: Promise<{ festivalId: string }>;
  searchParams: Promise<{ taak?: string }>;
}) {
  const { festivalId } = await params;
  const { taak } = await searchParams;
  const { festival, me } = await requireFestivalPage(festivalId);

  const [tasks, categories, members] = await Promise.all([
    prisma.task.findMany({
      where: { festivalId },
      include: taskInclude,
      orderBy: { createdAt: "desc" },
    }),
    prisma.taskCategory.findMany({ where: { festivalId }, orderBy: { sortOrder: "asc" } }),
    prisma.festivalMember.findMany({ where: { festivalId }, orderBy: { name: "asc" } }),
  ]);

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-6 p-6 md:p-8">
      <PageHeader
        eyebrow={festival.name}
        title="Taken"
        description="Alles wat nog gedaan moet worden. Een taak is pas écht klaar als hij in een vergadering is afgevinkt."
      />
      <TaskBoard
        festivalId={festivalId}
        tasks={tasks.map(toTaskDTO)}
        categories={categories.map(toCategoryDTO)}
        members={members.map(toMemberDTO)}
        meMemberId={me?.id ?? null}
        focusTaskId={taak}
      />
    </div>
  );
}
