"use server";

import { revalidatePath } from "next/cache";
import { auth } from "@/lib/auth";
import { prisma } from "@/lib/prisma";
import { festivalAccessWhere } from "@/lib/festivals/access";
import { putFile } from "@/lib/storage";
import type { SubmissionAnswers } from "@/lib/templates/answers";
import type { TemplateStructure } from "@/lib/templates/types";
import { extractDocumentText } from "@/lib/import/extract-document-text";
import { matchFieldsFromText, type MatchResult } from "@/lib/import/match-fields";

async function assertOwnedSubmission(submissionId: string) {
  const session = await auth();
  if (!session?.user) {
    throw new Error("Unauthorized");
  }

  const submission = await prisma.submission.findFirst({
    where: {
      id: submissionId,
      festivalYear: { festival: festivalAccessWhere(session.user.id) },
    },
    include: { festivalYear: { include: { festival: true } } },
  });

  if (!submission) {
    throw new Error("Not found");
  }

  return submission;
}

export async function saveSubmissionAction(
  submissionId: string,
  answers: SubmissionAnswers,
  status: "draft" | "ready"
) {
  await assertOwnedSubmission(submissionId);

  await prisma.submission.update({
    where: { id: submissionId },
    data: { answers: answers as unknown as object, status },
  });
}

export async function uploadAttachmentAction(
  submissionId: string,
  fieldKey: string,
  file: File
): Promise<{ fileId: string; filename: string }> {
  const session = await auth();
  const submission = await assertOwnedSubmission(submissionId);

  const buffer = Buffer.from(await file.arrayBuffer());
  const storageKey = await putFile(buffer);

  const fileAsset = await prisma.fileAsset.create({
    data: {
      ownerId: session!.user.id,
      festivalId: submission.festivalYear.festivalId,
      kind: "attachment",
      storageKey,
      mimeType: file.type || "application/octet-stream",
      filename: file.name,
      size: buffer.byteLength,
    },
  });

  const answers = submission.answers as unknown as SubmissionAnswers;
  answers.fields[fieldKey] = fileAsset.id;

  await prisma.submission.update({
    where: { id: submissionId },
    data: { answers: answers as unknown as object },
  });

  revalidatePath(
    `/festivals/${submission.festivalYear.festivalId}/${submission.festivalYear.year}`
  );

  return { fileId: fileAsset.id, filename: fileAsset.filename };
}

export interface ImportFromFileResult extends MatchResult {
  usedOcr: boolean;
}

// Best-effort import: reads a previous-year filled PDF/scan and tries to
// map its values onto this form's fields by looking for each field's
// known label in the extracted text (see lib/import/match-fields.ts).
// Nothing is saved here — the wizard shows the results for review first.
export async function importFromPreviousFileAction(
  submissionId: string,
  file: File
): Promise<ImportFromFileResult> {
  const submission = await assertOwnedSubmission(submissionId);

  const template = await prisma.formTemplate.findUniqueOrThrow({
    where: { id: submission.formTemplateId },
  });
  const structure = template.structure as unknown as TemplateStructure;

  const buffer = Buffer.from(await file.arrayBuffer());
  const mimeType = file.type || "application/pdf";

  const { pagesText, usedOcr } = await extractDocumentText(buffer, mimeType);
  const result = matchFieldsFromText(pagesText, structure);

  return { ...result, usedOcr };
}
