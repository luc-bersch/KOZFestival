import PDFDocument from "pdfkit";
import type {
  ChapterNode,
  FieldNode,
  TemplateStructure,
} from "@/lib/templates/types";
import { isChapter } from "@/lib/templates/types";
import type { SubmissionAnswers } from "@/lib/templates/answers";

const PAGE_MARGIN = 54;

// Brand palette (mirrors the app's violet accent), kept print-safe.
const COLOR_ACCENT = "#5B21B6";
const COLOR_ACCENT_SOFT = "#F1ECFB";
const COLOR_TEXT = "#1F1B2E";
const COLOR_MUTED = "#6B7280";
const COLOR_BORDER = "#DDD6E8";
const COLOR_RULE = "#E5E1F0";

export async function renderSubmissionPdf(
  title: string,
  structure: TemplateStructure,
  answers: SubmissionAnswers,
  attachmentFilenames: Map<string, string>
): Promise<Buffer> {
  const doc = new PDFDocument({ margin: PAGE_MARGIN, autoFirstPage: true, size: "A4" });
  const chunks: Buffer[] = [];
  doc.on("data", (chunk: Buffer) => chunks.push(chunk));
  const done = new Promise<Buffer>((resolve, reject) => {
    doc.on("end", () => resolve(Buffer.concat(chunks)));
    doc.on("error", reject);
  });

  writeTitleBlock(doc, title);

  for (const chapter of structure.chapters) {
    writeChapter(doc, chapter, 1, answers, attachmentFilenames);
  }

  if (answers.customChapters.length > 0) {
    writeSectionDivider(doc, "Extra hoofdstukken");
    for (const chapter of answers.customChapters) {
      ensureSpace(doc, 40);
      doc.font("Helvetica-Bold").fontSize(12).fillColor(COLOR_TEXT).text(chapter.title);
      doc.moveDown(0.2);
      doc.font("Helvetica").fontSize(10).fillColor(COLOR_TEXT).text(chapter.content || "-");
      doc.moveDown(0.9);
    }
  }

  doc.end();
  return done;
}

function contentWidth(doc: PDFKit.PDFDocument) {
  return doc.page.width - doc.page.margins.left - doc.page.margins.right;
}

// Also resets doc.x to the left margin: pdfkit's .text() with an explicit
// x permanently moves the cursor there for later implicit-x calls (used
// throughout this renderer for checkboxes/tables), so every write needs
// to re-anchor itself rather than trust doc.x wasn't left drifted.
function ensureSpace(doc: PDFKit.PDFDocument, height: number) {
  doc.x = doc.page.margins.left;
  if (doc.y + height > doc.page.height - doc.page.margins.bottom) {
    doc.addPage();
  }
}

function writeTitleBlock(doc: PDFKit.PDFDocument, title: string) {
  doc.font("Helvetica-Bold").fontSize(20).fillColor(COLOR_TEXT).text(title);
  doc.moveDown(0.3);
  const generatedAt = new Intl.DateTimeFormat("nl-NL", {
    dateStyle: "long",
    timeStyle: "short",
  }).format(new Date());
  doc.font("Helvetica").fontSize(9).fillColor(COLOR_MUTED).text(`Gegenereerd op ${generatedAt}`);
  doc.moveDown(0.5);
  doc
    .moveTo(doc.page.margins.left, doc.y)
    .lineTo(doc.page.width - doc.page.margins.right, doc.y)
    .lineWidth(2)
    .strokeColor(COLOR_ACCENT)
    .stroke();
  doc.moveDown(1);
}

function writeSectionDivider(doc: PDFKit.PDFDocument, title: string) {
  ensureSpace(doc, 50);
  doc.moveDown(0.3);
  doc.font("Helvetica-Bold").fontSize(15).fillColor(COLOR_ACCENT).text(title);
  doc
    .moveTo(doc.page.margins.left, doc.y + 2)
    .lineTo(doc.page.width - doc.page.margins.right, doc.y + 2)
    .lineWidth(1)
    .strokeColor(COLOR_RULE)
    .stroke();
  doc.moveDown(0.8);
}

function writeChapter(
  doc: PDFKit.PDFDocument,
  chapter: ChapterNode,
  depth: number,
  answers: SubmissionAnswers,
  attachmentFilenames: Map<string, string>
) {
  ensureSpace(doc, depth === 1 ? 60 : 40);

  if (depth === 1) {
    doc.moveDown(0.2);
    doc.font("Helvetica-Bold").fontSize(14).fillColor(COLOR_ACCENT).text(chapter.title);
    doc
      .moveTo(doc.page.margins.left, doc.y + 2)
      .lineTo(doc.page.width - doc.page.margins.right, doc.y + 2)
      .lineWidth(1)
      .strokeColor(COLOR_RULE)
      .stroke();
    doc.moveDown(0.6);
  } else {
    doc.font("Helvetica-Bold").fontSize(11).fillColor(COLOR_TEXT).text(chapter.title);
    doc.moveDown(0.4);
  }

  for (const child of chapter.children) {
    if (isChapter(child)) {
      writeChapter(doc, child, depth + 1, answers, attachmentFilenames);
    } else {
      writeField(doc, child, answers.fields[child.key], attachmentFilenames);
    }
  }
  doc.moveDown(depth === 1 ? 0.6 : 0.3);
}

function label(doc: PDFKit.PDFDocument, text: string) {
  ensureSpace(doc, 24);
  doc.x = doc.page.margins.left;
  doc.font("Helvetica-Bold").fontSize(9.5).fillColor(COLOR_MUTED).text(text.toUpperCase(), {
    characterSpacing: 0.3,
  });
}

function value(doc: PDFKit.PDFDocument, text: string) {
  doc.x = doc.page.margins.left;
  doc.font("Helvetica").fontSize(10.5).fillColor(COLOR_TEXT).text(text || "—");
}

function drawCheckbox(doc: PDFKit.PDFDocument, x: number, y: number, checked: boolean) {
  const size = 9;
  doc.rect(x, y, size, size).lineWidth(1).strokeColor(COLOR_ACCENT).stroke();
  if (checked) {
    doc
      .moveTo(x + 1.5, y + 4.5)
      .lineTo(x + 3.5, y + size - 1.5)
      .lineTo(x + size - 1.5, y + 1.5)
      .lineWidth(1.3)
      .strokeColor(COLOR_ACCENT)
      .stroke();
  }
  return size;
}

function writeCheckboxLine(doc: PDFKit.PDFDocument, checked: boolean, text: string) {
  ensureSpace(doc, 18);
  // Always anchor to the true left margin — pdfkit's .text() with an
  // explicit x permanently moves the cursor there for later implicit
  // calls, so reading doc.x here would compound drift across the page.
  const startX = doc.page.margins.left;
  const startY = doc.y;
  const size = drawCheckbox(doc, startX, startY + 1.5, checked);
  doc
    .font("Helvetica")
    .fontSize(10)
    .fillColor(COLOR_TEXT)
    .text(text, startX + size + 8, startY, { width: contentWidth(doc) - size - 8 });
  doc.x = startX;
  doc.moveDown(0.15);
}

function writeField(
  doc: PDFKit.PDFDocument,
  field: FieldNode,
  raw: unknown,
  attachmentFilenames: Map<string, string>
) {
  switch (field.type) {
    case "heading":
      ensureSpace(doc, 20);
      doc.font("Helvetica-Oblique").fontSize(9).fillColor(COLOR_MUTED).text(field.text);
      doc.moveDown(0.4);
      return;

    case "text":
    case "date":
    case "time":
    case "textarea":
      label(doc, field.label);
      value(doc, typeof raw === "string" ? raw : "");
      doc.moveDown(0.55);
      return;

    case "checkbox":
      writeCheckboxLine(doc, raw === true, field.label);
      doc.moveDown(0.35);
      return;

    case "choice": {
      label(doc, field.label);
      doc.moveDown(0.15);
      if (field.multiple) {
        const selected = Array.isArray(raw) ? (raw as string[]) : [];
        for (const option of field.options) {
          writeCheckboxLine(doc, selected.includes(option.value), option.label);
        }
      } else {
        const selectedLabel = field.options.find((o) => o.value === raw)?.label ?? "—";
        value(doc, selectedLabel);
      }
      doc.moveDown(0.4);
      return;
    }

    case "table": {
      label(doc, field.label);
      doc.moveDown(0.3);
      const rows = Array.isArray(raw) ? (raw as Record<string, string>[]) : [];
      drawTable(
        doc,
        field.columns.map((c) => c.label),
        rows.length > 0 ? rows.map((row) => field.columns.map((c) => row[c.key] || "")) : []
      );
      doc.moveDown(0.5);
      return;
    }

    case "repeatableSection": {
      label(doc, field.label);
      doc.moveDown(0.3);
      const instances = Array.isArray(raw) ? (raw as Record<string, string>[]) : [];
      if (instances.length === 0) {
        value(doc, "—");
      } else {
        instances.forEach((instance, index) => {
          ensureSpace(doc, 50);
          const boxStartY = doc.y;
          doc.font("Helvetica-Bold").fontSize(10.5).fillColor(COLOR_ACCENT).text(`${field.instanceLabel} ${index + 1}`);
          doc.moveDown(0.35);
          for (const subField of field.fields) {
            const subLabel = "label" in subField ? subField.label : subField.key;
            ensureSpace(doc, 24);
            doc.font("Helvetica-Bold").fontSize(8.5).fillColor(COLOR_MUTED).text(subLabel.toUpperCase());
            doc.font("Helvetica").fontSize(9.5).fillColor(COLOR_TEXT).text(instance[subField.key] || "—");
            doc.moveDown(0.3);
          }
          const boxEndY = doc.y;
          doc
            .lineWidth(0.75)
            .strokeColor(COLOR_BORDER)
            .moveTo(doc.page.margins.left - 8, boxStartY - 6)
            .lineTo(doc.page.margins.left - 8, boxEndY)
            .stroke();
          doc.moveDown(0.5);
        });
      }
      doc.moveDown(0.3);
      return;
    }

    case "attachment": {
      label(doc, field.label);
      doc.moveDown(0.15);
      const fileId = typeof raw === "string" ? raw : null;
      const filename = fileId ? attachmentFilenames.get(fileId) : undefined;
      if (filename) {
        ensureSpace(doc, 16);
        doc.x = doc.page.margins.left;
        doc
          .font("Helvetica")
          .fontSize(10)
          .fillColor(COLOR_ACCENT)
          .text(`Bijlage bijgevoegd: ${filename} (zie bijgevoegde pagina's)`);
      } else {
        value(doc, "Geen bijlage toegevoegd");
      }
      doc.moveDown(0.5);
      return;
    }

    default:
      return;
  }
}

// Draws a real bordered table with a filled header row, wrapping cell text
// and paginating rows that don't fit on the current page.
function drawTable(doc: PDFKit.PDFDocument, headerCells: string[], rows: string[][]) {
  const startX = doc.page.margins.left;
  const width = contentWidth(doc);
  const colWidth = width / headerCells.length;
  const padding = 5;

  function rowHeight(cells: string[], font: string, size: number) {
    doc.font(font).fontSize(size);
    let max = 0;
    for (const cell of cells) {
      const h = doc.heightOfString(cell || "—", { width: colWidth - padding * 2 });
      if (h > max) max = h;
    }
    return max + padding * 2;
  }

  function drawRow(cells: string[], opts: { bold?: boolean; fill?: string }) {
    const font = opts.bold ? "Helvetica-Bold" : "Helvetica";
    const size = opts.bold ? 8.5 : 9;
    const height = rowHeight(cells, font, size);
    ensureSpace(doc, height);
    const rowY = doc.y;

    if (opts.fill) {
      doc.rect(startX, rowY, width, height).fill(opts.fill);
    }

    doc.font(font).fontSize(size).fillColor(opts.bold ? COLOR_ACCENT : COLOR_TEXT);
    cells.forEach((cell, i) => {
      doc.text(cell || (opts.bold ? "" : "—"), startX + i * colWidth + padding, rowY + padding, {
        width: colWidth - padding * 2,
      });
    });

    doc.lineWidth(0.75).strokeColor(COLOR_BORDER);
    for (let i = 0; i <= headerCells.length; i++) {
      const x = startX + i * colWidth;
      doc.moveTo(x, rowY).lineTo(x, rowY + height).stroke();
    }
    doc.moveTo(startX, rowY + height).lineTo(startX + width, rowY + height).stroke();

    doc.x = startX;
    doc.y = rowY + height;
  }

  drawRow(headerCells, { bold: true, fill: COLOR_ACCENT_SOFT });
  if (rows.length === 0) {
    drawRow(
      headerCells.map(() => ""),
      {}
    );
  } else {
    for (const row of rows) drawRow(row, {});
  }
}
