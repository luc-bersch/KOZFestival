// Pure text helpers for search (safe to import from client components).

// Index-preserving fold: lowercases and strips accents one character at a
// time so positions in the folded text map 1:1 onto the original text.
function foldChar(char: string): string {
  const folded = char.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
  return folded.length === char.length ? folded : char;
}

export function fold(text: string): string {
  let out = "";
  for (const char of text) out += foldChar(char);
  return out;
}

export function queryTerms(query: string): string[] {
  return fold(query)
    .split(/\s+/)
    .map((t) => t.trim())
    .filter((t) => t.length > 0);
}

// Splits text into plain/highlighted parts for rendering search matches.
export function highlightParts(text: string, terms: string[]): { text: string; match: boolean }[] {
  if (terms.length === 0 || !text) return [{ text, match: false }];
  const folded = fold(text);
  const marks = new Array<boolean>(text.length).fill(false);
  for (const term of terms) {
    let index = folded.indexOf(term);
    while (index !== -1) {
      for (let i = index; i < index + term.length && i < marks.length; i += 1) marks[i] = true;
      index = folded.indexOf(term, index + term.length);
    }
  }
  const parts: { text: string; match: boolean }[] = [];
  let current = "";
  let currentMatch = marks[0] ?? false;
  for (let i = 0; i < text.length; i += 1) {
    if (marks[i] !== currentMatch) {
      parts.push({ text: current, match: currentMatch });
      current = "";
      currentMatch = marks[i];
    }
    current += text[i];
  }
  if (current) parts.push({ text: current, match: currentMatch });
  return parts;
}
