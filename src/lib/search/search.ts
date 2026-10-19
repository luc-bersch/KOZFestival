import { prisma } from "@/lib/prisma";
import { supplierCategoryLabel, taskStatusMeta, isTaskStatus } from "@/lib/tasks/constants";
import { fold, queryTerms } from "@/lib/search/text";

// Search is done in memory on purpose: a festival has dozens of meetings and
// a few hundred tasks, so this is instant, case- and accent-insensitive, and
// works identically on SQLite and Postgres (no FTS setup per database).

export type SearchHitType =
  | "meeting"
  | "decision"
  | "task"
  | "supplier"
  | "quote"
  | "act"
  | "runitem";

export interface SearchHit {
  type: SearchHitType;
  id: string;
  title: string;
  snippet: string;
  href: string;
  meta: string;
  date: string | null; // ISO
  score: number;
}

function makeSnippet(text: string, terms: string[], radius = 90): string {
  const flat = text.replace(/\s+/g, " ").trim();
  if (!flat) return "";
  const folded = fold(flat);
  let first = -1;
  for (const term of terms) {
    const index = folded.indexOf(term);
    if (index !== -1 && (first === -1 || index < first)) first = index;
  }
  if (first === -1) return flat.slice(0, radius * 2) + (flat.length > radius * 2 ? "…" : "");
  const start = Math.max(0, first - radius);
  const end = Math.min(flat.length, first + radius);
  return `${start > 0 ? "…" : ""}${flat.slice(start, end)}${end < flat.length ? "…" : ""}`;
}

interface Doc {
  type: SearchHitType;
  id: string;
  title: string;
  fields: { text: string; weight: number }[];
  snippetFrom: string[];
  href: string;
  meta: string;
  date: Date | null;
}

function score(doc: Doc, terms: string[]): number {
  let total = 0;
  for (const term of terms) {
    let termScore = 0;
    for (const field of doc.fields) {
      const folded = fold(field.text);
      let index = folded.indexOf(term);
      let count = 0;
      while (index !== -1 && count < 5) {
        count += 1;
        index = folded.indexOf(term, index + term.length);
      }
      termScore += count * field.weight;
    }
    if (termScore === 0) return 0; // every term must match somewhere
    total += termScore;
  }
  return total;
}

export async function searchFestival(festivalId: string, query: string): Promise<SearchHit[]> {
  const terms = queryTerms(query);
  if (terms.length === 0) return [];

  const [meetings, tasks, suppliers, acts, runItems] = await Promise.all([
    prisma.meeting.findMany({
      where: { festivalId },
      include: { decisions: true, festivalYear: true },
    }),
    prisma.task.findMany({
      where: { festivalId },
      include: { category: true, assignee: true },
    }),
    prisma.supplier.findMany({
      where: { festivalId },
      include: { quotes: { include: { festivalYear: true } } },
    }),
    prisma.act.findMany({
      where: { festivalYear: { festivalId } },
      include: { festivalYear: true, stage: true },
    }),
    prisma.runItem.findMany({
      where: { festivalYear: { festivalId } },
      include: { festivalYear: true, responsible: true },
    }),
  ]);

  const docs: Doc[] = [];

  for (const meeting of meetings) {
    const href = `/festivals/${festivalId}/vergaderingen/${meeting.id}`;
    docs.push({
      type: "meeting",
      id: meeting.id,
      title: meeting.title,
      fields: [
        { text: meeting.title, weight: 6 },
        { text: meeting.notes, weight: 1 },
        { text: meeting.agenda, weight: 1 },
        { text: meeting.location, weight: 1 },
      ],
      snippetFrom: [meeting.notes, meeting.agenda, meeting.location],
      href,
      meta: "Vergadering",
      date: meeting.date,
    });
    for (const decision of meeting.decisions) {
      docs.push({
        type: "decision",
        id: decision.id,
        title: decision.text,
        fields: [{ text: decision.text, weight: 5 }],
        snippetFrom: [decision.text],
        href: `${href}#besluit-${decision.id}`,
        meta: `Besluit · ${meeting.title}`,
        date: meeting.date,
      });
    }
  }

  for (const task of tasks) {
    const status = isTaskStatus(task.status) ? taskStatusMeta[task.status].label : task.status;
    docs.push({
      type: "task",
      id: task.id,
      title: task.title,
      fields: [
        { text: task.title, weight: 6 },
        { text: task.description, weight: 1 },
        { text: task.category?.name ?? "", weight: 2 },
        { text: task.assignee?.name ?? "", weight: 2 },
      ],
      snippetFrom: [task.description, task.title],
      href: `/festivals/${festivalId}/taken?taak=${task.id}`,
      meta: `Taak · ${status}`,
      date: task.dueDate,
    });
  }

  for (const supplier of suppliers) {
    const href = `/festivals/${festivalId}/leveranciers/${supplier.id}`;
    docs.push({
      type: "supplier",
      id: supplier.id,
      title: supplier.name,
      fields: [
        { text: supplier.name, weight: 6 },
        { text: supplierCategoryLabel(supplier.category), weight: 2 },
        { text: supplier.notes, weight: 1 },
        { text: supplier.contactName, weight: 2 },
      ],
      snippetFrom: [supplier.notes, supplierCategoryLabel(supplier.category)],
      href,
      meta: `Leverancier · ${supplierCategoryLabel(supplier.category)}`,
      date: null,
    });
    for (const quote of supplier.quotes) {
      docs.push({
        type: "quote",
        id: quote.id,
        title: `${supplier.name} – ${quote.description}`,
        fields: [
          { text: quote.description, weight: 5 },
          { text: supplier.name, weight: 3 },
          { text: quote.notes, weight: 1 },
        ],
        snippetFrom: [quote.notes, quote.description],
        href,
        meta: `Offerte ${quote.festivalYear.year}`,
        date: quote.quoteDate,
      });
    }
  }

  for (const act of acts) {
    docs.push({
      type: "act",
      id: act.id,
      title: act.name,
      fields: [
        { text: act.name, weight: 6 },
        { text: act.notes, weight: 1 },
        { text: act.contactName, weight: 2 },
        { text: act.stage?.name ?? "", weight: 2 },
      ],
      snippetFrom: [act.notes, act.stage?.name ?? ""],
      href: `/festivals/${festivalId}/${act.festivalYear.year}/programma`,
      meta: `Act ${act.festivalYear.year}${act.stage ? ` · ${act.stage.name}` : ""}`,
      date: act.date,
    });
  }

  for (const item of runItems) {
    docs.push({
      type: "runitem",
      id: item.id,
      title: item.title,
      fields: [
        { text: item.title, weight: 5 },
        { text: item.description, weight: 1 },
        { text: item.responsible?.name ?? "", weight: 2 },
      ],
      snippetFrom: [item.description, item.title],
      href: `/festivals/${festivalId}/${item.festivalYear.year}/draaiboek`,
      meta: `Draaiboek ${item.festivalYear.year}`,
      date: item.date,
    });
  }

  const hits: SearchHit[] = [];
  for (const doc of docs) {
    const s = score(doc, terms);
    if (s === 0) continue;
    const snippetSource =
      doc.snippetFrom.find((text) => terms.some((t) => fold(text).includes(t))) ??
      doc.snippetFrom.find(Boolean) ??
      "";
    hits.push({
      type: doc.type,
      id: doc.id,
      title: doc.title,
      snippet: makeSnippet(snippetSource, terms),
      href: doc.href,
      meta: doc.meta,
      date: doc.date ? doc.date.toISOString() : null,
      score: s,
    });
  }

  return hits.sort((a, b) => b.score - a.score || (b.date ?? "").localeCompare(a.date ?? ""));
}
