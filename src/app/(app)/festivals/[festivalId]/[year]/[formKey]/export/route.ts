import { NextResponse } from "next/server";
import { auth } from "@/lib/auth";
import { prisma } from "@/lib/prisma";
import { getFile } from "@/lib/storage";
import { getAccessibleFestivalYear } from "@/lib/festivals/access";
import { getLatestTemplate } from "@/lib/templates/data";
import { collectAttachmentFieldKeys, type TemplateStructure } from "@/lib/templates/types";
import type { SubmissionAnswers } from "@/lib/templates/answers";
import { renderSubmissionPdf } from "@/lib/pdf/render";
import { mergeAttachments, type AttachmentFile } from "@/lib/pdf/merge";

export async function GET(
  _request: Request,
  {
    params,
  }: {
    params: Promise<{
      festivalId: string;
      year: string;
      formKey: string;
    }>;
  }
) {
  const session = await auth();
  if (!session?.user) {
    return new NextResponse("Unauthorized", { status: 401 });
  }

  const { festivalId, year, formKey } = await params;
  const festivalYear = await getAccessibleFestivalYear(festivalId, Number(year), session.user.id);
  if (!festivalYear) {
    return new NextResponse("Not found", { status: 404 });
  }

  const template = await getLatestTemplate(festivalYear.festival.municipalityId, formKey);
  if (!template) {
    return new NextResponse("Not found", { status: 404 });
  }

  const submission = await prisma.submission.findFirst({
    where: { festivalYearId: festivalYear.id, formTemplateId: template.id },
  });
  if (!submission) {
    return new NextResponse("Er is nog niets ingevuld voor dit formulier.", { status: 404 });
  }

  const structure = template.structure as unknown as TemplateStructure;
  const answers = submission.answers as unknown as SubmissionAnswers;

  const attachmentKeys = collectAttachmentFieldKeys(structure);
  const attachmentFileIds = attachmentKeys
    .map((key) => answers.fields[key])
    .filter((value): value is string => typeof value === "string");

  const fileAssets =
    attachmentFileIds.length > 0
      ? await prisma.fileAsset.findMany({
          where: {
            id: { in: attachmentFileIds },
            OR: [{ ownerId: session.user.id }, { festivalId: festivalYear.festivalId }],
          },
        })
      : [];

  const attachmentFilenames = new Map(fileAssets.map((f) => [f.id, f.filename]));

  const baseBuffer = await renderSubmissionPdf(
    template.title,
    structure,
    answers,
    attachmentFilenames
  );

  const attachments: AttachmentFile[] = [];
  for (const asset of fileAssets) {
    const buffer = await getFile(asset.storageKey);
    attachments.push({ buffer, mimeType: asset.mimeType, filename: asset.filename });
  }

  const finalBuffer = await mergeAttachments(baseBuffer, attachments);

  return new NextResponse(new Uint8Array(finalBuffer), {
    headers: {
      "Content-Type": "application/pdf",
      "Content-Disposition": `attachment; filename="${formKey}-${year}.pdf"`,
    },
  });
}
