// Rasterizes every page of a PDF to a PNG buffer, for OCR on scanned pages
// (ones with no extractable text layer). Node-only — uses the legacy
// pdfjs-dist build (see extract-text.ts) paired with a native canvas.
// Both are dynamically imported (not statically at module-eval time) —
// native-binding packages loaded eagerly get bundled by Turbopack in a
// way that loses track of the platform-specific .node binary.
export async function renderPdfPagesToImages(
  buffer: Buffer,
  scale = 2
): Promise<Buffer[]> {
  const { createCanvas } = await import("@napi-rs/canvas");
  const pdfjs = await import("pdfjs-dist/legacy/build/pdf.mjs");

  const loadingTask = pdfjs.getDocument({
    data: new Uint8Array(buffer),
    useWorkerFetch: false,
    useSystemFonts: true,
  });
  const doc = await loadingTask.promise;

  const images: Buffer[] = [];
  for (let pageNumber = 1; pageNumber <= doc.numPages; pageNumber++) {
    const page = await doc.getPage(pageNumber);
    const viewport = page.getViewport({ scale });
    const canvas = createCanvas(
      Math.ceil(viewport.width),
      Math.ceil(viewport.height)
    );
    const context = canvas.getContext("2d");

    await page.render({
      canvas: null,
      canvasContext: context as unknown as CanvasRenderingContext2D,
      viewport,
    }).promise;

    images.push(await canvas.encode("png"));
  }

  await loadingTask.destroy();
  return images;
}
