"use client";

import { useState, useTransition } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  Download,
  FileText,
  Loader2,
  Paperclip,
  Plus,
  ScanText,
  Sparkles,
  Trash2,
  Upload,
} from "lucide-react";
import type {
  ChapterNode,
  FieldNode,
  TemplateStructure,
} from "@/lib/templates/types";
import { isChapter } from "@/lib/templates/types";
import type { SubmissionAnswers, CustomChapter } from "@/lib/templates/answers";
import type { FestivalSchedule } from "@/lib/schedule/types";
import type { DataSourceKey, DataValues } from "@/lib/festival-data/mapping";
import { FestivalDataBanner } from "@/components/festival-data/FestivalDataBanner";
import {
  saveSubmissionAction,
  uploadAttachmentAction,
  importFromPreviousFileAction,
  type ImportFromFileResult,
} from "@/app/(app)/festivals/[festivalId]/[year]/[formKey]/actions";
import { Button, LinkButton } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { cn } from "@/lib/utils";

interface Props {
  festivalId: string;
  year: number;
  formKey: string;
  submissionId: string;
  formTitle: string;
  structure: TemplateStructure;
  initialAnswers: SubmissionAnswers;
  newFieldKeys: string[];
  prefilledFromYear: number | null;
  schedule: FestivalSchedule;
  fieldSources: Record<string, DataSourceKey>;
  dataValues: DataValues;
}

export function SubmissionWizard({
  festivalId,
  year,
  formKey,
  submissionId,
  formTitle,
  structure,
  initialAnswers,
  newFieldKeys,
  prefilledFromYear,
  schedule,
  fieldSources,
  dataValues,
}: Props) {
  const [answers, setAnswers] = useState<SubmissionAnswers>(initialAnswers);
  const [isPending, startTransition] = useTransition();
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const newKeySet = new Set(newFieldKeys);

  function setFieldValue(key: string, value: unknown) {
    setSavedMessage(null);
    setAnswers((prev) => ({
      ...prev,
      fields: { ...prev.fields, [key]: value },
    }));
  }

  function save(status: "draft" | "ready") {
    startTransition(async () => {
      await saveSubmissionAction(submissionId, answers, status);
      setSavedMessage(status === "ready" ? "Opgeslagen als gereed" : "Concept opgeslagen");
    });
  }

  function addCustomChapter() {
    const chapter: CustomChapter = {
      id: crypto.randomUUID(),
      title: "Extra hoofdstuk",
      content: "",
    };
    setAnswers((prev) => ({
      ...prev,
      customChapters: [...prev.customChapters, chapter],
    }));
  }

  function updateCustomChapter(id: string, patch: Partial<CustomChapter>) {
    setAnswers((prev) => ({
      ...prev,
      customChapters: prev.customChapters.map((c) =>
        c.id === id ? { ...c, ...patch } : c
      ),
    }));
  }

  function removeCustomChapter(id: string) {
    setAnswers((prev) => ({
      ...prev,
      customChapters: prev.customChapters.filter((c) => c.id !== id),
    }));
  }

  return (
    <div className="flex min-w-0 flex-1 flex-col">
      <div className="sticky top-14 z-30 min-w-0 border-b border-border/60 bg-background/95 backdrop-blur-sm">
        <div className="mx-auto flex w-full min-w-0 max-w-4xl flex-wrap items-center justify-between gap-3 px-6 py-4">
          <div>
            <Link
              href={`/festivals/${festivalId}/${year}/vergunningen`}
              className="flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
            >
              <ArrowLeft className="size-3.5" />
              Formulieren
            </Link>
            <h1 className="mt-1 text-lg font-semibold tracking-tight">{formTitle}</h1>
          </div>
          <div className="flex items-center gap-2">
            {savedMessage && (
              <span className="flex items-center gap-1 text-sm text-emerald-600 dark:text-emerald-400">
                <Check className="size-3.5" />
                {savedMessage}
              </span>
            )}
            <Button
              type="button"
              variant="outline"
              disabled={isPending}
              onClick={() => save("draft")}
            >
              {isPending && <Loader2 className="size-4 animate-spin" />}
              Concept opslaan
            </Button>
            <Button type="button" disabled={isPending} onClick={() => save("ready")}>
              Markeer als gereed
            </Button>
            <ImportFromFileDialog submissionId={submissionId} setFieldValue={setFieldValue} />
            <LinkButton
              variant="outline"
              href={`/festivals/${festivalId}/${year}/${formKey}/export`}
            >
              <Download className="size-4" />
              PDF
            </LinkButton>
          </div>
        </div>
      </div>

      <div className="mx-auto flex w-full min-w-0 max-w-4xl flex-1 flex-col gap-8 px-6 py-8">
        <FestivalDataBanner
          dataHref={`/festivals/${festivalId}/${year}/gegevens`}
          structure={structure}
          fieldSources={fieldSources}
          values={dataValues}
          schedule={schedule}
          answers={answers}
          onApply={(next) => {
            setSavedMessage(null);
            setAnswers(next);
          }}
        />

        {prefilledFromYear && (
          <div className="flex items-start gap-3 rounded-xl border border-primary/20 bg-primary/5 px-4 py-3 text-sm">
            <Sparkles className="mt-0.5 size-4 shrink-0 text-primary" />
            <p className="text-foreground/80">
              Gegevens overgenomen uit <span className="font-medium">{prefilledFromYear}</span>.
              Velden gemarkeerd met{" "}
              <Badge variant="outline" className="border-primary/30 bg-primary/10 text-primary">
                Nieuw dit jaar
              </Badge>{" "}
              stonden nog niet in het formulier van {prefilledFromYear}.
            </p>
          </div>
        )}

        <nav className="flex min-w-0 flex-wrap gap-1.5">
          {structure.chapters.map((chapter) => (
            <a
              key={chapter.key}
              href={`#chapter-${chapter.key}`}
              className="rounded-full border border-border/60 bg-card px-3 py-1 text-xs font-medium text-muted-foreground transition-colors hover:border-primary/40 hover:text-foreground"
            >
              {chapter.title}
            </a>
          ))}
          <a
            href="#extra-hoofdstukken"
            className="rounded-full border border-dashed border-border/60 px-3 py-1 text-xs font-medium text-muted-foreground transition-colors hover:border-primary/40 hover:text-foreground"
          >
            Extra hoofdstukken
          </a>
        </nav>

        <div className="flex flex-col gap-6">
          {structure.chapters.map((chapter) => (
            <ChapterView
              key={chapter.key}
              chapter={chapter}
              depth={1}
              answers={answers}
              newKeySet={newKeySet}
              setFieldValue={setFieldValue}
              submissionId={submissionId}
            />
          ))}
        </div>

        <Card id="extra-hoofdstukken" className="scroll-mt-24 border-dashed border-border/60">
          <CardHeader className="flex-row items-center justify-between">
            <CardTitle className="text-base">Extra hoofdstukken / bijlagen</CardTitle>
            <Button type="button" variant="outline" size="sm" onClick={addCustomChapter}>
              <Plus className="size-3.5" />
              Hoofdstuk
            </Button>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <p className="text-sm text-muted-foreground">
              Voeg hier eigen hoofdstukken of bijlagen toe die niet in het standaardformulier
              staan. Deze worden aan het einde van het gegenereerde document toegevoegd.
            </p>
            {answers.customChapters.map((chapter) => (
              <div key={chapter.id} className="flex flex-col gap-2 rounded-lg border border-border/60 bg-muted/30 p-4">
                <div className="flex items-center gap-2">
                  <Input
                    value={chapter.title}
                    onChange={(e) => updateCustomChapter(chapter.id, { title: e.target.value })}
                    className="font-medium"
                  />
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    onClick={() => removeCustomChapter(chapter.id)}
                  >
                    <Trash2 className="size-4 text-destructive" />
                  </Button>
                </div>
                <Textarea
                  value={chapter.content}
                  onChange={(e) => updateCustomChapter(chapter.id, { content: e.target.value })}
                  rows={4}
                />
              </div>
            ))}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

function ChapterView({
  chapter,
  depth,
  answers,
  newKeySet,
  setFieldValue,
  submissionId,
}: {
  chapter: ChapterNode;
  depth: number;
  answers: SubmissionAnswers;
  newKeySet: Set<string>;
  setFieldValue: (key: string, value: unknown) => void;
  submissionId: string;
}) {
  const fields = (
    <div className="flex flex-col gap-5">
      {chapter.children.map((child) =>
        isChapter(child) ? (
          <div key={child.key} className="flex flex-col gap-4 border-t border-border/60 pt-5 first:border-t-0 first:pt-0">
            <h3 className="text-sm font-semibold text-foreground/90">{child.title}</h3>
            <ChapterView
              chapter={child}
              depth={depth + 1}
              answers={answers}
              newKeySet={newKeySet}
              setFieldValue={setFieldValue}
              submissionId={submissionId}
            />
          </div>
        ) : (
          <FieldView
            key={child.key}
            field={child}
            value={answers.fields[child.key]}
            isNew={newKeySet.has(child.key)}
            setFieldValue={setFieldValue}
            submissionId={submissionId}
          />
        )
      )}
    </div>
  );

  if (depth === 1) {
    return (
      <Card id={`chapter-${chapter.key}`} className="scroll-mt-24 border-border/60">
        <CardHeader>
          <CardTitle className="text-base">{chapter.title}</CardTitle>
        </CardHeader>
        <CardContent>{fields}</CardContent>
      </Card>
    );
  }

  return fields;
}

function FieldLabel({ label, isNew, htmlFor }: { label: string; isNew: boolean; htmlFor?: string }) {
  return (
    <Label htmlFor={htmlFor} className="flex items-center gap-2 font-medium">
      {label}
      {isNew && (
        <Badge variant="outline" className="border-primary/30 bg-primary/10 font-normal text-primary">
          Nieuw dit jaar
        </Badge>
      )}
    </Label>
  );
}

function FieldView({
  field,
  value,
  isNew,
  setFieldValue,
  submissionId,
}: {
  field: FieldNode;
  value: unknown;
  isNew: boolean;
  setFieldValue: (key: string, value: unknown) => void;
  submissionId: string;
}) {
  switch (field.type) {
    case "heading":
      return <p className="text-sm text-muted-foreground italic">{field.text}</p>;

    case "text":
    case "date":
    case "time":
      return (
        <div className="flex flex-col gap-1.5">
          <FieldLabel label={field.label} isNew={isNew} htmlFor={field.key} />
          <Input
            id={field.key}
            type={field.type === "text" ? "text" : field.type}
            value={typeof value === "string" ? value : ""}
            onChange={(e) => setFieldValue(field.key, e.target.value)}
          />
        </div>
      );

    case "textarea":
      return (
        <div className="flex flex-col gap-1.5">
          <FieldLabel label={field.label} isNew={isNew} htmlFor={field.key} />
          <Textarea
            id={field.key}
            value={typeof value === "string" ? value : ""}
            onChange={(e) => setFieldValue(field.key, e.target.value)}
            rows={3}
          />
        </div>
      );

    case "checkbox":
      return (
        <div className="flex items-center gap-2">
          <Checkbox
            id={field.key}
            checked={value === true}
            onCheckedChange={(checked) => setFieldValue(field.key, checked === true)}
          />
          <FieldLabel label={field.label} isNew={isNew} htmlFor={field.key} />
        </div>
      );

    case "choice":
      if (field.multiple) {
        const selected = Array.isArray(value) ? (value as string[]) : [];
        return (
          <div className="flex flex-col gap-2">
            <FieldLabel label={field.label} isNew={isNew} />
            <div className="flex flex-col gap-2">
              {field.options.map((option) => (
                <div key={option.value} className="flex items-center gap-2">
                  <Checkbox
                    id={`${field.key}-${option.value}`}
                    checked={selected.includes(option.value)}
                    onCheckedChange={(checked) => {
                      const next = checked
                        ? [...selected, option.value]
                        : selected.filter((v) => v !== option.value);
                      setFieldValue(field.key, next);
                    }}
                  />
                  <Label htmlFor={`${field.key}-${option.value}`} className="font-normal">
                    {option.label}
                  </Label>
                </div>
              ))}
            </div>
          </div>
        );
      }
      return (
        <div className="flex flex-col gap-2">
          <FieldLabel label={field.label} isNew={isNew} />
          <RadioGroup
            value={typeof value === "string" ? value : undefined}
            onValueChange={(next) => setFieldValue(field.key, next)}
          >
            {field.options.map((option) => (
              <div key={option.value} className="flex items-center gap-2">
                <RadioGroupItem id={`${field.key}-${option.value}`} value={option.value} />
                <Label htmlFor={`${field.key}-${option.value}`} className="font-normal">
                  {option.label}
                </Label>
              </div>
            ))}
          </RadioGroup>
        </div>
      );

    case "table": {
      const rows = Array.isArray(value) ? (value as Record<string, string>[]) : [];
      return (
        <div className="flex flex-col gap-2">
          <FieldLabel label={field.label} isNew={isNew} />
          <div className="overflow-x-auto rounded-lg border border-border/60">
            <Table>
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  {field.columns.map((col) => (
                    <TableHead key={col.key}>{col.label}</TableHead>
                  ))}
                  <TableHead className="w-9" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row, index) => (
                  <TableRow key={index} className="hover:bg-transparent">
                    {field.columns.map((col) => (
                      <TableCell key={col.key} className="p-1.5">
                        <Input
                          value={row[col.key] ?? ""}
                          onChange={(e) => {
                            const next = rows.slice();
                            next[index] = { ...next[index], [col.key]: e.target.value };
                            setFieldValue(field.key, next);
                          }}
                          className="h-8"
                        />
                      </TableCell>
                    ))}
                    <TableCell className="p-1.5">
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon-sm"
                        onClick={() => setFieldValue(field.key, rows.filter((_, i) => i !== index))}
                      >
                        <Trash2 className="size-3.5 text-destructive" />
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="w-fit"
            onClick={() => {
              const emptyRow: Record<string, string> = {};
              for (const col of field.columns) emptyRow[col.key] = "";
              setFieldValue(field.key, [...rows, emptyRow]);
            }}
          >
            <Plus className="size-3.5" />
            Regel toevoegen
          </Button>
        </div>
      );
    }

    case "repeatableSection": {
      const instances = Array.isArray(value) ? (value as Record<string, string>[]) : [];
      return (
        <div className="flex flex-col gap-3">
          <FieldLabel label={field.label} isNew={isNew} />
          {instances.map((instance, index) => (
            <Card key={index} className="border-border/60 bg-muted/30 shadow-none">
              <CardHeader className="flex-row items-center justify-between py-3">
                <CardTitle className="text-sm font-medium text-foreground/90">
                  {field.instanceLabel} {index + 1}
                </CardTitle>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  onClick={() => setFieldValue(field.key, instances.filter((_, i) => i !== index))}
                >
                  <Trash2 className="size-3.5 text-destructive" />
                </Button>
              </CardHeader>
              <CardContent className="flex flex-col gap-3">
                {field.fields.map((subField) => (
                  <div key={subField.key} className="flex flex-col gap-1.5">
                    <Label className="font-normal text-foreground/80">
                      {"label" in subField ? subField.label : ""}
                    </Label>
                    {subField.type === "textarea" ? (
                      <Textarea
                        value={instance[subField.key] ?? ""}
                        onChange={(e) => {
                          const next = instances.slice();
                          next[index] = { ...next[index], [subField.key]: e.target.value };
                          setFieldValue(field.key, next);
                        }}
                        rows={3}
                        className="bg-background"
                      />
                    ) : (
                      <Input
                        value={instance[subField.key] ?? ""}
                        onChange={(e) => {
                          const next = instances.slice();
                          next[index] = { ...next[index], [subField.key]: e.target.value };
                          setFieldValue(field.key, next);
                        }}
                        className="bg-background"
                      />
                    )}
                  </div>
                ))}
              </CardContent>
            </Card>
          ))}
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="w-fit"
            onClick={() => setFieldValue(field.key, [...instances, {}])}
          >
            <Plus className="size-3.5" />
            {field.instanceLabel} toevoegen
          </Button>
        </div>
      );
    }

    case "attachment":
      return (
        <AttachmentFieldView
          field={field}
          fileId={typeof value === "string" ? value : null}
          isNew={isNew}
          setFieldValue={setFieldValue}
          submissionId={submissionId}
        />
      );

    default:
      return null;
  }
}

function AttachmentFieldView({
  field,
  fileId,
  isNew,
  setFieldValue,
  submissionId,
}: {
  field: { key: string; label: string };
  fileId: string | null;
  isNew: boolean;
  setFieldValue: (key: string, value: unknown) => void;
  submissionId: string;
}) {
  const [isUploading, setIsUploading] = useState(false);
  const [filename, setFilename] = useState<string | null>(null);

  return (
    <div className="flex flex-col gap-1.5">
      <FieldLabel label={field.label} isNew={isNew} />
      <label
        className={cn(
          "flex cursor-pointer items-center gap-3 rounded-lg border border-dashed border-border/60 px-4 py-3 text-sm transition-colors hover:border-primary/40 hover:bg-accent/40",
          isUploading && "pointer-events-none opacity-60"
        )}
      >
        <input
          type="file"
          disabled={isUploading}
          className="hidden"
          onChange={async (e) => {
            const file = e.target.files?.[0];
            if (!file) return;
            setIsUploading(true);
            try {
              const result = await uploadAttachmentAction(submissionId, field.key, file);
              setFieldValue(field.key, result.fileId);
              setFilename(result.filename);
            } finally {
              setIsUploading(false);
            }
          }}
        />
        {isUploading ? (
          <Loader2 className="size-4 shrink-0 animate-spin text-muted-foreground" />
        ) : fileId ? (
          <Paperclip className="size-4 shrink-0 text-primary" />
        ) : (
          <Upload className="size-4 shrink-0 text-muted-foreground" />
        )}
        <span className={fileId ? "text-foreground" : "text-muted-foreground"}>
          {fileId ? filename ?? "Bestand geüpload" : "Klik om een bestand te uploaden"}
        </span>
        {fileId && (
          <a
            href={`/api/files/${fileId}`}
            target="_blank"
            rel="noreferrer"
            onClick={(e) => e.stopPropagation()}
            className="ml-auto flex items-center gap-1 text-xs text-primary underline-offset-4 hover:underline"
          >
            <FileText className="size-3.5" />
            Bekijken
          </a>
        )}
      </label>
    </div>
  );
}

function ImportFromFileDialog({
  submissionId,
  setFieldValue,
}: {
  submissionId: string;
  setFieldValue: (key: string, value: unknown) => void;
}) {
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [isPending, startTransition] = useTransition();
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ImportFromFileResult | null>(null);
  const [accepted, setAccepted] = useState<Record<string, boolean>>({});
  const [edited, setEdited] = useState<Record<string, string>>({});

  const recognized = result?.candidates.filter((c) => c.value !== undefined) ?? [];
  const unrecognized = result?.candidates.filter((c) => c.value === undefined) ?? [];

  function reset() {
    setFile(null);
    setResult(null);
    setError(null);
    setAccepted({});
    setEdited({});
  }

  function analyze() {
    if (!file) return;
    setError(null);
    startTransition(async () => {
      try {
        const res = await importFromPreviousFileAction(submissionId, file);
        setResult(res);
        const initialAccepted: Record<string, boolean> = {};
        for (const c of res.candidates) {
          // Checkbox/choice matches are pre-checked more cautiously: a
          // blank form's boilerplate option text can look like a match
          // even when nothing was actually selected.
          if (c.value !== undefined && c.type !== "checkbox" && c.type !== "choice") {
            initialAccepted[c.key] = true;
          }
        }
        setAccepted(initialAccepted);
      } catch {
        setError("Analyseren van het bestand is mislukt.");
      }
    });
  }

  function apply() {
    if (!result) return;
    for (const candidate of result.candidates) {
      if (!accepted[candidate.key]) continue;
      const override = edited[candidate.key];
      setFieldValue(candidate.key, override !== undefined ? override : candidate.value);
    }
    setOpen(false);
    reset();
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) reset();
      }}
    >
      <DialogTrigger render={<Button type="button" variant="outline" />}>
        <ScanText className="size-4" />
        Importeer uit vorig bestand
      </DialogTrigger>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Importeer uit vorig bestand</DialogTitle>
          <DialogDescription>
            Upload een eerder ingevulde versie van dit formulier (PDF of foto/scan). We zoeken
            automatisch naar bekende velden en tonen de gevonden waarden hieronder ter controle
            — er wordt niets toegepast zonder dat u het bevestigt.
          </DialogDescription>
        </DialogHeader>

        {!result && (
          <div className="flex flex-col gap-4">
            <label className="flex cursor-pointer items-center gap-3 rounded-lg border border-dashed border-border/60 px-4 py-3 text-sm transition-colors hover:border-primary/40 hover:bg-accent/40">
              <input
                type="file"
                accept="application/pdf,image/png,image/jpeg"
                className="hidden"
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              />
              <Upload className="size-4 shrink-0 text-muted-foreground" />
              <span className={file ? "text-foreground" : "text-muted-foreground"}>
                {file ? file.name : "Klik om een PDF of foto/scan te kiezen"}
              </span>
            </label>
            {error && <p className="text-sm text-destructive">{error}</p>}
          </div>
        )}

        {result && (
          <div className="flex max-h-96 flex-col gap-4 overflow-y-auto">
            {result.usedOcr && (
              <p className="flex items-center gap-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:bg-amber-500/10 dark:text-amber-400">
                <AlertTriangle className="size-3.5 shrink-0" />
                Dit bestand had geen doorzoekbare tekst, dus is tekstherkenning (OCR) gebruikt.
                Controleer de waarden extra goed, vooral bij handschrift.
              </p>
            )}
            {recognized.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                Er zijn geen bekende velden herkend in dit bestand.
              </p>
            ) : (
              <div className="flex flex-col gap-2">
                {recognized.map((candidate) => (
                  <div
                    key={candidate.key}
                    className="flex items-start gap-3 rounded-lg border border-border/60 p-3"
                  >
                    <Checkbox
                      className="mt-1"
                      checked={accepted[candidate.key] ?? false}
                      onCheckedChange={(checked) =>
                        setAccepted((prev) => ({ ...prev, [candidate.key]: checked === true }))
                      }
                    />
                    <div className="flex flex-1 flex-col gap-1">
                      <span className="text-xs font-medium text-muted-foreground">
                        {candidate.label}
                      </span>
                      {typeof candidate.value === "boolean" || Array.isArray(candidate.value) ? (
                        <span className="text-sm">
                          {typeof candidate.value === "boolean"
                            ? candidate.value
                              ? "Ja"
                              : "Nee"
                            : (candidate.value as string[]).join(", ")}
                        </span>
                      ) : (
                        <Input
                          value={edited[candidate.key] ?? (candidate.value as string) ?? ""}
                          onChange={(e) =>
                            setEdited((prev) => ({ ...prev, [candidate.key]: e.target.value }))
                          }
                          className="h-8"
                        />
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
            {(unrecognized.length > 0 || result.unsupported.length > 0) && (
              <p className="text-xs text-muted-foreground">
                {unrecognized.length > 0 &&
                  `${unrecognized.length} veld(en) niet herkend. `}
                {result.unsupported.length > 0 &&
                  `Tabellen en herhaalde secties (${result.unsupported
                    .map((u) => u.label)
                    .join(", ")}) worden niet automatisch geïmporteerd.`}{" "}
                Vul deze handmatig aan.
              </p>
            )}
          </div>
        )}

        <DialogFooter>
          {!result ? (
            <Button type="button" disabled={!file || isPending} onClick={analyze}>
              {isPending && <Loader2 className="size-4 animate-spin" />}
              Analyseren
            </Button>
          ) : (
            <>
              <Button type="button" variant="ghost" onClick={reset}>
                Opnieuw
              </Button>
              <Button
                type="button"
                disabled={recognized.length === 0}
                onClick={apply}
              >
                Toepassen op formulier
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
