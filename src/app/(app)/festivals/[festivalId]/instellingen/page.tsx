import { prisma } from "@/lib/prisma";
import { requireFestivalPage } from "@/lib/festivals/access";
import { PageHeader } from "@/components/common/PageHeader";
import { TeamSettings } from "@/components/settings/TeamSettings";
import { CategorySettings } from "@/components/settings/CategorySettings";
import { toCategoryDTO, toMemberDTO } from "@/lib/tasks/dto";

export default async function SettingsPage({
  params,
}: {
  params: Promise<{ festivalId: string }>;
}) {
  const { festivalId } = await params;
  const { festival, userId } = await requireFestivalPage(festivalId);

  const [members, categories] = await Promise.all([
    prisma.festivalMember.findMany({ where: { festivalId }, orderBy: [{ role: "desc" }, { name: "asc" }] }),
    prisma.taskCategory.findMany({ where: { festivalId }, orderBy: { sortOrder: "asc" } }),
  ]);

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-6 p-6 md:p-8">
      <PageHeader
        eyebrow={festival.name}
        title="Team & categorieën"
        description="Wie werkt er mee, en hoe verdeel je het werk?"
      />
      <TeamSettings
        festivalId={festivalId}
        members={members.map(toMemberDTO)}
        isOwner={festival.ownerId === userId}
      />
      <CategorySettings festivalId={festivalId} categories={categories.map(toCategoryDTO)} />
    </div>
  );
}
