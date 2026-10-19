"use client";

import { useState } from "react";
import Link from "next/link";
import { CalendarDays, Check, Database, Wand2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { applyFestivalData, type DataSourceKey, type DataValues } from "@/lib/festival-data/mapping";
import type { FestivalSchedule } from "@/lib/schedule/types";
import type { SubmissionAnswers } from "@/lib/templates/answers";
import type { TemplateStructure } from "@/lib/templates/types";

// Shown at the top of a permit form: the form is filled from the festival's
// shared data (organizer, location, dates & times). The data itself is
// edited once, on the "Festivalgegevens" page.
export function FestivalDataBanner({
  dataHref,
  structure,
  fieldSources,
  values,
  schedule,
  answers,
  onApply,
}: {
  dataHref: string;
  structure: TemplateStructure;
  fieldSources: Record<string, DataSourceKey>;
  values: DataValues;
  schedule: FestivalSchedule;
  answers: SubmissionAnswers;
  onApply: (next: SubmissionAnswers) => void;
}) {
  const [appliedCount, setAppliedCount] = useState<number | null>(null);

  const { answers: next, filled } = applyFestivalData({
    structure,
    fieldSources,
    values,
    schedule,
    answers,
  });
  const changing = filled.filter(
    (key) => JSON.stringify(next.fields[key]) !== JSON.stringify(answers.fields[key])
  ).length;

  const days = schedule.eventDays.length;
  const hasData = filled.length > 0;

  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-3 rounded-xl border border-primary/20 bg-primary/[0.03] px-4 py-3">
      <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
        <Database className="size-4" />
      </div>
      <div className="min-w-0 flex-1 basis-64">
        <p className="text-sm font-medium">Gekoppeld aan je festivalgegevens</p>
        <p className="text-sm text-muted-foreground">
          {hasData ? (
            <>
              {filled.length} velden komen uit je organisator-, locatie- en planninggegevens
              {days > 0 && (
                <span className="inline-flex items-center gap-1">
                  {" "}
                  (<CalendarDays className="size-3" />
                  {days} {days === 1 ? "evenementdag" : "evenementdagen"})
                </span>
              )}
              .
            </>
          ) : (
            "Vul eerst je festivalgegevens in, dan kan dit formulier ze automatisch overnemen."
          )}
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {appliedCount !== null && (
          <span className="flex items-center gap-1 text-sm text-emerald-600 dark:text-emerald-400">
            <Check className="size-3.5" />
            {appliedCount === 0 ? "Alles was al actueel" : `${appliedCount} velden bijgewerkt`}
          </span>
        )}
        {hasData && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={changing === 0}
            title={changing === 0 ? "Alle gekoppelde velden zijn al actueel" : undefined}
            onClick={() => {
              onApply(next);
              setAppliedCount(changing);
            }}
          >
            <Wand2 className="size-3.5" />
            {changing > 0 ? `Bijwerken (${changing})` : "Actueel"}
          </Button>
        )}
        <Link
          href={dataHref}
          className="text-sm text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
        >
          Gegevens aanpassen
        </Link>
      </div>
    </div>
  );
}
