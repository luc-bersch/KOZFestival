import { diffWords } from "diff";

export interface DiffPart {
  value: string;
  added: boolean;
  removed: boolean;
}

// Word-level diff between a template version's stored source text and a
// newly-uploaded revision's extracted text. Purely informational — used
// to highlight likely-changed passages for whoever maps the new version,
// never a blocking check (see plan: Revision / Diff / Prefill Flow).
export function diffSourceText(previousPages: string[], newPages: string[]): DiffPart[] {
  const previousText = previousPages.join("\n\n");
  const newText = newPages.join("\n\n");

  return diffWords(previousText, newText).map((part) => ({
    value: part.value,
    added: part.added ?? false,
    removed: part.removed ?? false,
  }));
}
