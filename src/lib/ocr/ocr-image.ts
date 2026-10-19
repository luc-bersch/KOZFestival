// Local OCR (no external API, no cost) — reasonable for typed/printed
// text, weak on handwriting. Used as a fallback when a PDF page has no
// extractable text layer (i.e. it's a scan), or when the uploaded file
// is an image outright. Dynamically imported — see render-page-image.ts.
export async function ocrImages(images: Buffer[]): Promise<string[]> {
  const { createWorker } = await import("tesseract.js");
  const worker = await createWorker("nld+eng");
  try {
    const results: string[] = [];
    for (const image of images) {
      const {
        data: { text },
      } = await worker.recognize(image);
      results.push(text);
    }
    return results;
  } finally {
    await worker.terminate();
  }
}
