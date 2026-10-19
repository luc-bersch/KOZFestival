import type {
  ChapterNode,
  ChoiceFieldNode,
  FieldNode,
  TemplateStructure,
} from "@/lib/templates/types";
import { isChapter } from "@/lib/templates/types";

interface MatchableField {
  key: string;
  label: string;
  type: FieldNode["type"];
  options?: ChoiceFieldNode["options"];
  multiple?: boolean;
}

export interface UnsupportedField {
  key: string;
  label: string;
  type: "table" | "repeatableSection";
}

export interface FieldCandidate {
  key: string;
  label: string;
  type: FieldNode["type"];
  value: unknown;
  confidence: "high" | "low";
}

export interface MatchResult {
  candidates: FieldCandidate[];
  unsupported: UnsupportedField[];
}

function flattenMatchableFields(structure: TemplateStructure) {
  const simple: MatchableField[] = [];
  const unsupported: UnsupportedField[] = [];
  // Every chapter title, field label, and choice option label in the
  // template — used to catch a field that was actually left blank, where
  // the "captured" text is really the next section's heading spilling
  // into the gap (see normalizeVocab below).
  const vocabulary: string[] = [];

  function walk(nodes: (ChapterNode | FieldNode)[]) {
    for (const node of nodes) {
      if (isChapter(node)) {
        vocabulary.push(node.title);
        walk(node.children);
        continue;
      }
      if (node.type === "heading") continue;
      if (node.type === "attachment") {
        vocabulary.push(node.label);
        continue;
      }
      if (node.type === "table" || node.type === "repeatableSection") {
        unsupported.push({ key: node.key, label: node.label, type: node.type });
        vocabulary.push(node.label);
        continue;
      }
      vocabulary.push(node.label);
      if (node.type === "choice") {
        for (const option of node.options) vocabulary.push(option.label);
      }
      simple.push({
        key: node.key,
        label: node.label,
        type: node.type,
        options: node.type === "choice" ? node.options : undefined,
        multiple: node.type === "choice" ? node.multiple : undefined,
      });
    }
  }

  walk(structure.chapters);
  return { simple, unsupported, vocabulary };
}

function normalizeVocab(text: string): string {
  return text
    .toLowerCase()
    .replace(/^\s*\d+[.)]?\s*/, "") // leading "3 " / "3. " chapter numbering
    .replace(/[.,;:()/]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

// True if `rawValue` contains another field/chapter's label text — a
// strong signal that this field was actually left blank and we've
// captured the start of the next section instead of a real answer.
function containsOtherVocabulary(
  rawValue: string,
  ownLabel: string,
  vocabulary: string[]
): boolean {
  const normalizedValue = normalizeVocab(rawValue);
  const ownNormalized = normalizeVocab(ownLabel);
  for (const entry of vocabulary) {
    const normalizedEntry = normalizeVocab(entry);
    if (normalizedEntry.length < 6 || normalizedEntry === ownNormalized) continue;
    if (normalizedValue.includes(normalizedEntry)) return true;
  }
  return false;
}

function parseValueForField(field: MatchableField, rawValue: string): unknown {
  if (!rawValue) return undefined;

  if (field.type === "checkbox") {
    const lower = rawValue.toLowerCase();
    const hasJa = /\bja\b/.test(lower);
    const hasNee = /\bnee\b/.test(lower);
    if (hasJa && !hasNee) return true;
    if (hasNee && !hasJa) return false;
    return undefined;
  }

  if (field.type === "choice" && field.options) {
    const lower = rawValue.toLowerCase();
    const matched = field.options.filter((o) => lower.includes(o.label.toLowerCase()));
    if (matched.length === 0) return undefined;
    return field.multiple ? matched.map((o) => o.value) : matched[0].value;
  }

  // text / date / time / textarea — cap length, a runaway match usually
  // means the next field's label wasn't found in this document at all.
  const maxLength = field.type === "textarea" ? 400 : 45;
  return rawValue.length > maxLength ? undefined : rawValue;
}

// Best-effort: finds each known field's label in the extracted text (in
// template order) and takes the text up to the next found label as its
// value. Works reasonably when the source document follows roughly the
// same structure as the current template — which holds for "a previous
// year's filled version of (close to) this same form". Tables and
// repeatable sections are intentionally not attempted.
export function matchFieldsFromText(
  pagesText: string[],
  structure: TemplateStructure
): MatchResult {
  const { simple, unsupported, vocabulary } = flattenMatchableFields(structure);
  const fullText = pagesText.join("\n\n");
  const lowerText = fullText.toLowerCase();

  const positions: (number | null)[] = [];
  let cursor = 0;
  for (const field of simple) {
    const labelLower = field.label.toLowerCase();
    const idx = lowerText.indexOf(labelLower, cursor);
    if (idx === -1) {
      positions.push(null);
      continue;
    }
    positions.push(idx);
    cursor = idx + labelLower.length;
  }

  const candidates: FieldCandidate[] = simple.map((field, i) => {
    const pos = positions[i];
    if (pos === null) {
      return { key: field.key, label: field.label, type: field.type, value: undefined, confidence: "low" };
    }

    const valueStart = pos + field.label.length;
    let valueEnd = fullText.length;
    for (let j = i + 1; j < simple.length; j++) {
      const nextPos = positions[j];
      if (nextPos !== null) {
        valueEnd = nextPos;
        break;
      }
    }

    const rawValue = fullText.slice(valueStart, valueEnd).trim();
    if (containsOtherVocabulary(rawValue, field.label, vocabulary)) {
      return { key: field.key, label: field.label, type: field.type, value: undefined, confidence: "low" };
    }
    const value = parseValueForField(field, rawValue);
    return {
      key: field.key,
      label: field.label,
      type: field.type,
      value,
      confidence: value === undefined ? "low" : "high",
    };
  });

  return { candidates, unsupported };
}
