"use server";

import { auth } from "@/lib/auth";
import { prisma } from "@/lib/prisma";
import { putFile } from "@/lib/storage";
import { extractPdfText } from "@/lib/pdf/extract-text";
import { diffSourceText, type DiffPart } from "@/lib/templates/diff";
import { getLatestTemplate } from "@/lib/templates/data";
import {
  templateStructureSchema,
  assertUniqueKeys,
} from "@/lib/templates/schema";

export interface AnalyzeRevisionResult {
  diffParts: DiffPart[];
  structureJson: string;
  suggestedTitle: string;
  sourceFileId: string;
  extractedPages: string[];
  previousVersion: number | null;
}

export async function analyzeRevisionAction(
  municipalityId: string,
  formKey: string,
  file: File
): Promise<AnalyzeRevisionResult> {
  const session = await auth();
  if (!session?.user) {
    throw new Error("Unauthorized");
  }

  const buffer = Buffer.from(await file.arrayBuffer());
  const extractedPages = await extractPdfText(buffer);

  const storageKey = await putFile(buffer);
  const sourceFile = await prisma.fileAsset.create({
    data: {
      ownerId: session.user.id,
      kind: "source_pdf",
      storageKey,
      mimeType: file.type || "application/pdf",
      filename: file.name,
      size: buffer.byteLength,
    },
  });

  const previous = await getLatestTemplate(municipalityId, formKey);
  const diffParts = diffSourceText(
    (previous?.sourceText as unknown as string[]) ?? [],
    extractedPages
  );

  const structureJson = JSON.stringify(
    previous?.structure ?? { chapters: [] },
    null,
    2
  );

  return {
    diffParts,
    structureJson,
    suggestedTitle: previous?.title ?? file.name.replace(/\.pdf$/i, ""),
    sourceFileId: sourceFile.id,
    extractedPages,
    previousVersion: previous?.version ?? null,
  };
}

export interface SaveTemplateVersionResult {
  success: boolean;
  error?: string;
  version?: number;
}

export async function saveNewTemplateVersionAction(
  municipalityId: string,
  formKey: string,
  title: string,
  structureJson: string,
  sourceFileId: string,
  extractedPages: string[]
): Promise<SaveTemplateVersionResult> {
  const session = await auth();
  if (!session?.user) {
    return { success: false, error: "Unauthorized" };
  }

  let parsedJson: unknown;
  try {
    parsedJson = JSON.parse(structureJson);
  } catch {
    return { success: false, error: "Ongeldige JSON." };
  }

  const parsed = templateStructureSchema.safeParse(parsedJson);
  if (!parsed.success) {
    return { success: false, error: "De structuur voldoet niet aan het verwachte formaat." };
  }

  const duplicateKey = assertUniqueKeys(parsed.data.chapters);
  if (duplicateKey) {
    return { success: false, error: `Dubbele sleutel gevonden: "${duplicateKey}".` };
  }

  const previous = await getLatestTemplate(municipalityId, formKey);
  const nextVersion = (previous?.version ?? 0) + 1;

  await prisma.formTemplate.create({
    data: {
      municipalityId,
      formKey,
      version: nextVersion,
      title,
      structure: parsed.data as unknown as object,
      sourceText: extractedPages,
      sourceFileId,
      createdById: session.user.id,
    },
  });

  return { success: true, version: nextVersion };
}
