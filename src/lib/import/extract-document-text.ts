import { extractPdfText } from "@/lib/pdf/extract-text";
import { renderPdfPagesToImages } from "@/lib/pdf/render-page-image";
import { ocrImages } from "@/lib/ocr/ocr-image";

const IMAGE_MIME_TYPES = new Set(["image/png", "image/jpeg", "image/jpg"]);

// Average characters per page below which a PDF is treated as scanned
// (no usable text layer) rather than digitally typed.
const MIN_CHARS_PER_PAGE = 20;

export interface ExtractedDocument {
  pagesText: string[];
  usedOcr: boolean;
}

// Prefers a PDF's real text layer (free, exact) and only falls back to
// local OCR when there isn't one (scanned pages) or the file is an image.
export async function extractDocumentText(
  buffer: Buffer,
  mimeType: string
): Promise<ExtractedDocument> {
  if (IMAGE_MIME_TYPES.has(mimeType)) {
    const [text] = await ocrImages([buffer]);
    return { pagesText: [text], usedOcr: true };
  }

  const pagesText = await extractPdfText(buffer);
  const totalChars = pagesText.reduce((sum, page) => sum + page.trim().length, 0);
  const avgCharsPerPage = pagesText.length > 0 ? totalChars / pagesText.length : 0;

  if (avgCharsPerPage >= MIN_CHARS_PER_PAGE) {
    return { pagesText, usedOcr: false };
  }

  // No usable text layer — rasterize and OCR each page instead.
  const images = await renderPdfPagesToImages(buffer);
  const ocrPagesText = await ocrImages(images);
  return { pagesText: ocrPagesText, usedOcr: true };
}
