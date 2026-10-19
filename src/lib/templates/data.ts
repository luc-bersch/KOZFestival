import { prisma } from "@/lib/prisma";
import { collectFieldKeys, type TemplateStructure } from "@/lib/templates/types";
import { emptyAnswers, type SubmissionAnswers } from "@/lib/templates/answers";
import { loadFestivalData } from "@/lib/festival-data/load";
import { applyFestivalData, fieldSourcesForForm } from "@/lib/festival-data/mapping";
import type { FormTemplate } from "@prisma/client";

export async function getMunicipalities() {
  return prisma.municipality.findMany({ orderBy: { name: "asc" } });
}

export async function getMunicipalityBySlug(slug: string) {
  return prisma.municipality.findUnique({ where: { slug } });
}

// Latest version of every distinct form for a municipality — the form
// catalog shown when an organizer picks a municipality.
export async function getFormCatalog(municipalityId: string) {
  const templates = await prisma.formTemplate.findMany({
    where: { municipalityId },
    orderBy: [{ formKey: "asc" }, { version: "desc" }],
  });

  const latestByFormKey = new Map<string, FormTemplate>();
  for (const template of templates) {
    if (!latestByFormKey.has(template.formKey)) {
      latestByFormKey.set(template.formKey, template);
    }
  }
  return Array.from(latestByFormKey.values());
}

export async function getLatestTemplate(municipalityId: string, formKey: string) {
  return prisma.formTemplate.findFirst({
    where: { municipalityId, formKey },
    orderBy: { version: "desc" },
  });
}

// Most recent submission this festival has for the same municipality+form,
// from a different festival year — the prefill source.
async function findPriorSubmission(
  festivalId: string,
  currentFestivalYearId: string,
  municipalityId: string,
  formKey: string
) {
  return prisma.submission.findFirst({
    where: {
      festivalYear: { festivalId, id: { not: currentFestivalYearId } },
      formTemplate: { municipalityId, formKey },
    },
    include: { formTemplate: true, festivalYear: true },
    orderBy: { festivalYear: { year: "desc" } },
  });
}

export interface SubmissionWithPrefillInfo {
  submissionId: string;
  answers: SubmissionAnswers;
  newFieldKeys: Set<string>;
  prefilledFromYear: number | null;
}

// Finds or creates the submission for (festivalYear, latest template of
// this municipality+formKey), prefilling from the most recent prior year's
// submission for the same festival and flagging fields that are new since
// that prior submission's template version.
export async function getOrCreateSubmission(
  festivalYearId: string,
  festivalId: string,
  template: FormTemplate
): Promise<SubmissionWithPrefillInfo> {
  const existing = await prisma.submission.findFirst({
    where: { festivalYearId, formTemplateId: template.id },
  });

  if (existing) {
    return {
      submissionId: existing.id,
      answers: existing.answers as unknown as SubmissionAnswers,
      newFieldKeys: new Set(),
      prefilledFromYear: null,
    };
  }

  const prior = await findPriorSubmission(
    festivalId,
    festivalYearId,
    template.municipalityId,
    template.formKey
  );

  let answers = emptyAnswers();
  let newFieldKeys = new Set<string>();
  let prefilledFromYear: number | null = null;

  if (prior) {
    const priorAnswers = prior.answers as unknown as SubmissionAnswers;
    const currentKeys = collectFieldKeys(template.structure as unknown as TemplateStructure);
    const priorKeys = collectFieldKeys(
      prior.formTemplate.structure as unknown as TemplateStructure
    );

    const fields: Record<string, unknown> = {};
    for (const key of currentKeys) {
      if (key in priorAnswers.fields) {
        fields[key] = priorAnswers.fields[key];
      }
    }

    answers = { fields, customChapters: [] };
    newFieldKeys = new Set([...currentKeys].filter((key) => !priorKeys.has(key)));
    prefilledFromYear = prior.festivalYear.year;
  }

  // The festival-wide data (organizer details, location, dates & times) is
  // the source of truth for the fields it covers, for this year.
  const structure = template.structure as unknown as TemplateStructure;
  const festivalData = await loadFestivalData(festivalYearId);
  answers = applyFestivalData({
    structure,
    fieldSources: fieldSourcesForForm(template.formKey, structure),
    values: festivalData.values,
    schedule: festivalData.schedule,
    answers,
  }).answers;

  const created = await prisma.submission.create({
    data: {
      festivalYearId,
      formTemplateId: template.id,
      answers: answers as unknown as object,
    },
  });

  return {
    submissionId: created.id,
    answers,
    newFieldKeys,
    prefilledFromYear,
  };
}
