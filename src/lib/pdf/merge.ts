import { PDFDocument } from "pdf-lib";

export interface AttachmentFile {
  buffer: Buffer;
  mimeType: string;
  filename: string;
}

// Appends each attachment as trailing pages onto the base content PDF:
// PDF attachments have their pages copied in directly, images are placed
// on a new page each. Unsupported types are skipped (their presence is
// still noted in the content pages via the attachment field's caption).
export async function mergeAttachments(
  baseBuffer: Buffer,
  attachments: AttachmentFile[]
): Promise<Buffer> {
  const outDoc = await PDFDocument.load(baseBuffer);

  for (const attachment of attachments) {
    if (attachment.mimeType === "application/pdf") {
      const srcDoc = await PDFDocument.load(attachment.buffer);
      const pages = await outDoc.copyPages(srcDoc, srcDoc.getPageIndices());
      for (const page of pages) {
        outDoc.addPage(page);
      }
      continue;
    }

    if (attachment.mimeType === "image/jpeg" || attachment.mimeType === "image/jpg") {
      const image = await outDoc.embedJpg(attachment.buffer);
      addImagePage(outDoc, image);
      continue;
    }

    if (attachment.mimeType === "image/png") {
      const image = await outDoc.embedPng(attachment.buffer);
      addImagePage(outDoc, image);
      continue;
    }

    // Unsupported attachment type (e.g. .docx) — skip merging, the content
    // pages already note that this attachment exists.
  }

  const bytes = await outDoc.save();
  return Buffer.from(bytes);
}

function addImagePage(
  doc: PDFDocument,
  image: Awaited<ReturnType<PDFDocument["embedJpg"]>>
) {
  const pageWidth = 595.28; // A4 at 72dpi
  const pageHeight = 841.89;
  const margin = 40;
  const maxWidth = pageWidth - margin * 2;
  const maxHeight = pageHeight - margin * 2;

  const scale = Math.min(maxWidth / image.width, maxHeight / image.height, 1);
  const width = image.width * scale;
  const height = image.height * scale;

  const page = doc.addPage([pageWidth, pageHeight]);
  page.drawImage(image, {
    x: (pageWidth - width) / 2,
    y: (pageHeight - height) / 2,
    width,
    height,
  });
}
