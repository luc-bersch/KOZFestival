import { notFound, redirect } from "next/navigation";
import { auth } from "@/lib/auth";
import { getAccessibleFestivalYear } from "@/lib/festivals/access";
import { getLatestTemplate, getOrCreateSubmission } from "@/lib/templates/data";
import { SubmissionWizard } from "@/components/wizard/SubmissionWizard";
import type { TemplateStructure } from "@/lib/templates/types";
import { loadFestivalData } from "@/lib/festival-data/load";
import { fieldSourcesForForm } from "@/lib/festival-data/mapping";

export default async function FormPage({
  params,
}: {
  params: Promise<{
    festivalId: string;
    year: string;
    formKey: string;
  }>;
}) {
  const session = await auth();
  if (!session?.user) {
    redirect("/login");
  }

  const { festivalId, year, formKey } = await params;
  const yearNumber = Number(year);
  const festivalYear = await getAccessibleFestivalYear(festivalId, yearNumber, session.user.id);
  if (!festivalYear) {
    notFound();
  }

  const template = await getLatestTemplate(festivalYear.festival.municipalityId, formKey);
  if (!template) {
    notFound();
  }

  const { submissionId, answers, newFieldKeys, prefilledFromYear } =
    await getOrCreateSubmission(festivalYear.id, festivalId, template);

  const festivalData = await loadFestivalData(festivalYear.id);
  const structure = template.structure as unknown as TemplateStructure;

  return (
    <SubmissionWizard
      festivalId={festivalId}
      year={yearNumber}
      formKey={formKey}
      submissionId={submissionId}
      formTitle={template.title}
      structure={structure}
      initialAnswers={answers}
      newFieldKeys={[...newFieldKeys]}
      prefilledFromYear={prefilledFromYear}
      schedule={festivalData.schedule}
      fieldSources={fieldSourcesForForm(formKey, structure)}
      dataValues={festivalData.values}
    />
  );
}
