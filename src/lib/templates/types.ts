// Shape of FormTemplate.structure. A template is a tree of chapters,
// bottoming out in field nodes. Every node (chapter or field) carries a
// stable `key` — that key is what lets a new template version carry over
// prefill/"new this year" matching against a submission built on a prior
// version (see the revision/diff flow in the plan).

export type FieldType =
  | "text"
  | "textarea"
  | "date"
  | "time"
  | "checkbox"
  | "choice"
  | "table"
  | "repeatableSection"
  | "attachment"
  | "heading";

interface BaseNode {
  key: string;
}

// Tags a table/textarea field as holding festival date-and-time data, so
// the shared schedule widget (src/lib/schedule) knows what to fill in
// automatically. "eventBuildupBreakdown" / "buildupBreakdown" cover
// fields that combine multiple categories into one table or paragraph.
export type ScheduleRole =
  | "event"
  | "buildup"
  | "breakdown"
  | "soundcheck"
  | "eventBuildupBreakdown"
  | "buildupBreakdown";

export interface HeadingNode extends BaseNode {
  type: "heading";
  text: string;
}

export interface TextFieldNode extends BaseNode {
  type: "text" | "textarea" | "date" | "time";
  label: string;
  scheduleRole?: ScheduleRole;
}

export interface CheckboxFieldNode extends BaseNode {
  type: "checkbox";
  label: string;
}

export interface ChoiceOption {
  value: string;
  label: string;
}

export interface ChoiceFieldNode extends BaseNode {
  type: "choice";
  label: string;
  options: ChoiceOption[];
  multiple: boolean;
}

export interface TableColumn {
  key: string;
  label: string;
}

export interface TableFieldNode extends BaseNode {
  type: "table";
  label: string;
  columns: TableColumn[];
  scheduleRole?: ScheduleRole;
}

export interface RepeatableSectionNode extends BaseNode {
  type: "repeatableSection";
  label: string;
  instanceLabel: string; // e.g. "Scenario", used as "Scenario 1", "Scenario 2"...
  fields: FieldNode[];
}

export interface AttachmentFieldNode extends BaseNode {
  type: "attachment";
  label: string;
}

export type FieldNode =
  | TextFieldNode
  | CheckboxFieldNode
  | ChoiceFieldNode
  | TableFieldNode
  | RepeatableSectionNode
  | AttachmentFieldNode
  | HeadingNode;

export interface ChapterNode extends BaseNode {
  type: "chapter";
  title: string;
  children: (ChapterNode | FieldNode)[];
}

export interface TemplateStructure {
  chapters: ChapterNode[];
}

export function isChapter(
  node: ChapterNode | FieldNode
): node is ChapterNode {
  return node.type === "chapter";
}

// Flatten a template into its leaf field nodes (skips chapters and headings),
// used for prefill matching and "new this year" detection by key.
export function collectFieldKeys(structure: TemplateStructure): Set<string> {
  const keys = new Set<string>();

  function walk(nodes: (ChapterNode | FieldNode)[]) {
    for (const node of nodes) {
      if (isChapter(node)) {
        walk(node.children);
      } else if (node.type !== "heading") {
        keys.add(node.key);
      }
    }
  }

  walk(structure.chapters);
  return keys;
}

// All schedule-tagged fields in a template (see ScheduleRole) — the
// shared festival schedule widget uses this to know which of this form's
// own fields it can fill in automatically.
export function collectScheduleFields(
  structure: TemplateStructure
): FieldNode[] {
  const fields: FieldNode[] = [];

  function walk(nodes: (ChapterNode | FieldNode)[]) {
    for (const node of nodes) {
      if (isChapter(node)) {
        walk(node.children);
      } else if ("scheduleRole" in node && node.scheduleRole) {
        fields.push(node);
      }
    }
  }

  walk(structure.chapters);
  return fields;
}

// Keys of all attachment fields in a template, used to find which
// uploaded files belong to a submission when exporting/merging its PDF.
export function collectAttachmentFieldKeys(
  structure: TemplateStructure
): string[] {
  const keys: string[] = [];

  function walk(nodes: (ChapterNode | FieldNode)[]) {
    for (const node of nodes) {
      if (isChapter(node)) {
        walk(node.children);
      } else if (node.type === "attachment") {
        keys.push(node.key);
      }
    }
  }

  walk(structure.chapters);
  return keys;
}
