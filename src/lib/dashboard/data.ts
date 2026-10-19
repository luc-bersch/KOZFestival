import { prisma } from "@/lib/prisma";
import { getFormCatalog } from "@/lib/templates/data";
import { festivalAccessWhere } from "@/lib/festivals/access";

export type TaskStatus = "not-started" | "draft";

export interface OpenTask {
  festivalId: string;
  festivalName: string;
  year: number;
  municipalityName: string;
  formKey: string;
  formTitle: string;
  status: TaskStatus;
}

export interface FestivalYearSummary {
  festivalId: string;
  festivalName: string;
  municipalityName: string;
  year: number;
  totalForms: number;
  doneForms: number;
}

export interface DashboardData {
  festivalCount: number;
  festivalIds: string[];
  openTasks: OpenTask[];
  yearSummaries: FestivalYearSummary[];
}

export async function getDashboardData(userId: string): Promise<DashboardData> {
  const festivals = await prisma.festival.findMany({
    where: festivalAccessWhere(userId),
    orderBy: { createdAt: "desc" },
    include: {
      municipality: true,
      years: {
        orderBy: { year: "desc" },
        include: {
          submissions: { include: { formTemplate: true } },
        },
      },
    },
  });

  const openTasks: OpenTask[] = [];
  const yearSummaries: FestivalYearSummary[] = [];

  // Cache form catalogs per municipality so we don't re-query per year.
  const catalogCache = new Map<string, Awaited<ReturnType<typeof getFormCatalog>>>();

  for (const festival of festivals) {
    if (!catalogCache.has(festival.municipalityId)) {
      catalogCache.set(festival.municipalityId, await getFormCatalog(festival.municipalityId));
    }
    const catalog = catalogCache.get(festival.municipalityId)!;

    for (const year of festival.years) {
      const submissionByFormKey = new Map(
        year.submissions.map((s) => [s.formTemplate.formKey, s])
      );

      let doneForms = 0;
      for (const template of catalog) {
        const submission = submissionByFormKey.get(template.formKey);
        if (submission?.status === "ready") {
          doneForms += 1;
          continue;
        }
        openTasks.push({
          festivalId: festival.id,
          festivalName: festival.name,
          year: year.year,
          municipalityName: festival.municipality.name,
          formKey: template.formKey,
          formTitle: template.title,
          status: submission ? "draft" : "not-started",
        });
      }

      yearSummaries.push({
        festivalId: festival.id,
        festivalName: festival.name,
        municipalityName: festival.municipality.name,
        year: year.year,
        totalForms: catalog.length,
        doneForms,
      });
    }
  }

  return {
    festivalCount: festivals.length,
    festivalIds: festivals.map((f) => f.id),
    openTasks,
    yearSummaries,
  };
}
