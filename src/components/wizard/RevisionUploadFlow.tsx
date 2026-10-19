"use client";

import { useState, useTransition } from "react";
import { Loader2, Sparkles, Upload } from "lucide-react";
import type { DiffPart } from "@/lib/templates/diff";
import {
  analyzeRevisionAction,
  saveNewTemplateVersionAction,
} from "@/app/(app)/festivals/[festivalId]/[year]/upload-revision/actions";
import { Button, LinkButton } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Card, CardContent } from "@/components/ui/card";

interface FormOption {
  formKey: string;
  title: string;
  version: number;
}

interface Props {
  festivalId: string;
  year: number;
  municipalityId: string;
  forms: FormOption[];
}

export function RevisionUploadFlow({ festivalId, year, municipalityId, forms }: Props) {
  const [formKey, setFormKey] = useState(forms[0]?.formKey ?? "");
  const [file, setFile] = useState<File | null>(null);
  const [isPending, startTransition] = useTransition();
  const [error, setError] = useState<string | null>(null);

  const [diffParts, setDiffParts] = useState<DiffPart[] | null>(null);
  const [structureJson, setStructureJson] = useState("");
  const [title, setTitle] = useState("");
  const [sourceFileId, setSourceFileId] = useState<string | null>(null);
  const [extractedPages, setExtractedPages] = useState<string[]>([]);
  const [previousVersion, setPreviousVersion] = useState<number | null>(null);
  const [saveResult, setSaveResult] = useState<string | null>(null);

  function analyze() {
    if (!file || !formKey) return;
    setError(null);
    startTransition(async () => {
      try {
        const result = await analyzeRevisionAction(municipalityId, formKey, file);
        setDiffParts(result.diffParts);
        setStructureJson(result.structureJson);
        setTitle(result.suggestedTitle);
        setSourceFileId(result.sourceFileId);
        setExtractedPages(result.extractedPages);
        setPreviousVersion(result.previousVersion);
      } catch {
        setError("Analyseren van de PDF is mislukt.");
      }
    });
  }

  function save() {
    if (!sourceFileId) return;
    setError(null);
    startTransition(async () => {
      const result = await saveNewTemplateVersionAction(
        municipalityId,
        formKey,
        title,
        structureJson,
        sourceFileId,
        extractedPages
      );
      if (result.success) {
        setSaveResult(`Opgeslagen als versie ${result.version}.`);
      } else {
        setError(result.error ?? "Opslaan is mislukt.");
      }
    });
  }

  return (
    <div className="flex flex-col gap-6">
      {!diffParts && (
        <Card className="border-border/60">
          <CardContent className="flex flex-col gap-4">
            <div className="flex flex-col gap-1.5">
              <Label>Formulier</Label>
              <Select
                value={formKey}
                onValueChange={(next) => {
                  if (next) setFormKey(next);
                }}
              >
                <SelectTrigger className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {forms.map((f) => (
                    <SelectItem key={f.formKey} value={f.formKey}>
                      {f.title} (huidige versie {f.version})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="revision-file">Nieuwe PDF van de gemeente</Label>
              <label
                htmlFor="revision-file"
                className="flex cursor-pointer items-center gap-3 rounded-lg border border-dashed border-border/60 px-4 py-3 text-sm transition-colors hover:border-primary/40 hover:bg-accent/40"
              >
                <Upload className="size-4 shrink-0 text-muted-foreground" />
                <span className={file ? "text-foreground" : "text-muted-foreground"}>
                  {file ? file.name : "Klik om een PDF te kiezen"}
                </span>
              </label>
              <input
                id="revision-file"
                type="file"
                accept="application/pdf"
                className="hidden"
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              />
            </div>
            <Button type="button" disabled={!file || isPending} onClick={analyze} className="w-fit">
              {isPending && <Loader2 className="size-4 animate-spin" />}
              Analyseren
            </Button>
          </CardContent>
        </Card>
      )}

      {error && (
        <p className="rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>
      )}

      {diffParts && !saveResult && (
        <div className="flex flex-col gap-6">
          <div>
            <h2 className="mb-2 text-base font-medium">
              Verschillen t.o.v.{" "}
              {previousVersion ? `versie ${previousVersion}` : "de vorige versie (geen gevonden)"}
            </h2>
            <div className="max-h-64 overflow-y-auto whitespace-pre-wrap rounded-lg border border-border/60 bg-card p-3 text-sm leading-relaxed">
              {diffParts.map((part, index) => (
                <span
                  key={index}
                  className={
                    part.added
                      ? "rounded bg-emerald-100 text-emerald-900 dark:bg-emerald-500/20 dark:text-emerald-300"
                      : part.removed
                        ? "rounded bg-red-100 text-red-900 line-through dark:bg-red-500/20 dark:text-red-300"
                        : "text-muted-foreground"
                  }
                >
                  {part.value}
                </span>
              ))}
            </div>
          </div>

          <div className="flex flex-col gap-3">
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="revision-title">Titel</Label>
              <Input id="revision-title" value={title} onChange={(e) => setTitle(e.target.value)} />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="revision-structure">
                Structuur (velden/hoofdstukken), overgenomen uit de vorige versie &mdash; pas aan
                waar nodig. Sleutels (&quot;key&quot;) die u laat staan, blijven gekoppeld aan
                vorig jaar se antwoorden.
              </Label>
              <Textarea
                id="revision-structure"
                value={structureJson}
                onChange={(e) => setStructureJson(e.target.value)}
                rows={20}
                className="font-mono text-xs"
              />
            </div>
          </div>

          <div className="flex items-center gap-3">
            <Button type="button" disabled={isPending} onClick={save}>
              {isPending && <Loader2 className="size-4 animate-spin" />}
              Opslaan als nieuwe versie
            </Button>
            <Button type="button" variant="ghost" onClick={() => setDiffParts(null)}>
              Annuleren
            </Button>
          </div>
        </div>
      )}

      {saveResult && (
        <Card className="border-emerald-200 bg-emerald-50 dark:border-emerald-500/30 dark:bg-emerald-500/10">
          <CardContent className="flex flex-col gap-3">
            <p className="flex items-center gap-2 text-sm text-emerald-800 dark:text-emerald-300">
              <Sparkles className="size-4" />
              {saveResult}
            </p>
            <LinkButton href={`/festivals/${festivalId}/${year}/vergunningen`} className="w-fit">
              Terug naar formulieren
            </LinkButton>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
