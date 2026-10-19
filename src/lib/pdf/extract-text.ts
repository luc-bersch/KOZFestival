// Server-side text extraction from an uploaded municipality PDF, used as
// the diff baseline against the previous template version (see plan:
// Revision / Diff / Prefill Flow). Uses the Node-compatible "legacy" build
// since this runs outside a browser (no DOM/worker environment).
export async function extractPdfText(buffer: Buffer): Promise<string[]> {
  const pdfjs = await import("pdfjs-dist/legacy/build/pdf.mjs");

  const loadingTask = pdfjs.getDocument({
    data: new Uint8Array(buffer),
    useWorkerFetch: false,
    useSystemFonts: true,
  });
  const doc = await loadingTask.promise;

  const pages: string[] = [];
  for (let pageNumber = 1; pageNumber <= doc.numPages; pageNumber++) {
    const page = await doc.getPage(pageNumber);
    const content = await page.getTextContent();
    const text = content.items
      .map((item) => ("str" in item ? item.str : ""))
      .join(" ")
      .replace(/\s+/g, " ")
      .trim();
    pages.push(text);
  }

  await loadingTask.destroy();
  return pages;
}
