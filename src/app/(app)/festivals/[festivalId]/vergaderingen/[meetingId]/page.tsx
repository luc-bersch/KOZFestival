import { notFound } from "next/navigation";
import { prisma } from "@/lib/prisma";
import { requireFestivalPage } from "@/lib/festivals/access";
import { PageHeader } from "@/components/common/PageHeader";
import { MeetingWorkspace } from "@/components/meetings/MeetingWorkspace";
import { taskInclude, toCategoryDTO, toMemberDTO, toTaskDTO } from "@/lib/tasks/dto";
import { toDateTimeInput } from "@/lib/format";

export default async function MeetingPage({
  params,
}: {
  params: Promise<{ festivalId: string; meetingId: string }>;
}) {
  const { festivalId, meetingId } = await params;
  const { festival } = await requireFestivalPage(festivalId);

  const meeting = await prisma.meeting.findFirst({
    where: { id: meetingId, festivalId },
    include: {
      decisions: { orderBy: [{ sortOrder: "asc" }, { createdAt: "asc" }] },
      attendees: true,
    },
  });
  if (!meeting) notFound();

  const [tasks, categories, members, years] = await Promise.all([
    prisma.task.findMany({
      where: { festivalId },
      include: taskInclude,
      orderBy: { createdAt: "asc" },
    }),
    prisma.taskCategory.findMany({ where: { festivalId }, orderBy: { sortOrder: "asc" } }),
    prisma.festivalMember.findMany({ where: { festivalId }, orderBy: { name: "asc" } }),
    prisma.festivalYear.findMany({ where: { festivalId }, orderBy: { year: "desc" } }),
  ]);

  // Only the tasks that matter for this meeting: everything still open, plus
  // what was created or checked off here.
  const relevantTasks = tasks.filter(
    (t) =>
      t.status !== "done" || t.sourceMeetingId === meetingId || t.completedMeetingId === meetingId
  );

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-6 p-6 md:p-8">
      <PageHeader
        eyebrow={festival.name}
        title="Vergadering"
        back={{ href: `/festivals/${festivalId}/vergaderingen`, label: "Alle vergaderingen" }}
      />
      <MeetingWorkspace
        festivalId={festivalId}
        meeting={{
          id: meeting.id,
          title: meeting.title,
          date: toDateTimeInput(meeting.date),
          location: meeting.location,
          agenda: meeting.agenda,
          notes: meeting.notes,
          status: meeting.status === "held" ? "held" : "planned",
          festivalYearId: meeting.festivalYearId,
        }}
        decisions={meeting.decisions.map((d) => ({ id: d.id, text: d.text }))}
        members={members.map(toMemberDTO)}
        presentMemberIds={meeting.attendees.filter((a) => a.present).map((a) => a.memberId)}
        years={years.map((y) => ({ id: y.id, year: y.year }))}
        tasks={relevantTasks.map(toTaskDTO)}
        categories={categories.map(toCategoryDTO)}
      />
    </div>
  );
}
