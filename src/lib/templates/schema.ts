import { z } from "zod";
import type { ChapterNode, FieldNode } from "@/lib/templates/types";

const headingSchema = z.object({
  key: z.string().min(1),
  type: z.literal("heading"),
  text: z.string(),
});

const textFieldSchema = z.object({
  key: z.string().min(1),
  type: z.enum(["text", "textarea", "date", "time"]),
  label: z.string(),
});

const checkboxFieldSchema = z.object({
  key: z.string().min(1),
  type: z.literal("checkbox"),
  label: z.string(),
});

const choiceOptionSchema = z.object({
  value: z.string(),
  label: z.string(),
});

const choiceFieldSchema = z.object({
  key: z.string().min(1),
  type: z.literal("choice"),
  label: z.string(),
  options: z.array(choiceOptionSchema).min(1),
  multiple: z.boolean(),
});

const tableColumnSchema = z.object({
  key: z.string().min(1),
  label: z.string(),
});

const tableFieldSchema = z.object({
  key: z.string().min(1),
  type: z.literal("table"),
  label: z.string(),
  columns: z.array(tableColumnSchema).min(1),
});

// Repeatable-section sub-fields are kept to simple types — matches how
// every hand-authored template so far uses them (short narrative blocks).
const repeatableSectionFieldSchema = z.union([
  textFieldSchema,
  checkboxFieldSchema,
  choiceFieldSchema,
]);

const repeatableSectionSchema = z.object({
  key: z.string().min(1),
  type: z.literal("repeatableSection"),
  label: z.string(),
  instanceLabel: z.string(),
  fields: z.array(repeatableSectionFieldSchema).min(1),
});

const attachmentFieldSchema = z.object({
  key: z.string().min(1),
  type: z.literal("attachment"),
  label: z.string(),
});

const fieldNodeSchema: z.ZodType<FieldNode> = z.union([
  textFieldSchema,
  checkboxFieldSchema,
  choiceFieldSchema,
  tableFieldSchema,
  repeatableSectionSchema,
  attachmentFieldSchema,
  headingSchema,
]);

const chapterNodeSchema: z.ZodType<ChapterNode> = z.lazy(() =>
  z.object({
    key: z.string().min(1),
    type: z.literal("chapter"),
    title: z.string(),
    children: z.array(z.union([chapterNodeSchema, fieldNodeSchema])),
  })
);

export const templateStructureSchema = z.object({
  chapters: z.array(chapterNodeSchema).min(1),
});

export function assertUniqueKeys(chapters: ChapterNode[]): string | null {
  const seen = new Set<string>();

  function walk(nodes: (ChapterNode | FieldNode)[]): string | null {
    for (const node of nodes) {
      if (seen.has(node.key)) {
        return node.key;
      }
      seen.add(node.key);
      if (node.type === "chapter") {
        const duplicate = walk(node.children);
        if (duplicate) return duplicate;
      } else if (node.type === "repeatableSection") {
        for (const sub of node.fields) {
          if (seen.has(sub.key)) return sub.key;
        }
      }
    }
    return null;
  }

  return walk(chapters);
}
