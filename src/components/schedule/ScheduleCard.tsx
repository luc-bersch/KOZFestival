"use client";

import { useState, useTransition } from "react";
import { Calendar, Check, Loader2, Plus, Trash2, Wand2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  emptySchedule,
  scheduleCategoryLabels,
  type FestivalSchedule,
  type ScheduleEntry,
} from "@/lib/schedule/types";
import { saveFestivalScheduleAction } from "@/app/(app)/festivals/[festivalId]/[year]/actions";

interface Props {
  festivalYearId: string;
  initialSchedule: FestivalSchedule;
  hasApplicableFields?: boolean;
  onApply?: (schedule: FestivalSchedule) => void;
}

export function ScheduleCard({
  festivalYearId,
  initialSchedule,
  hasApplicableFields,
  onApply,
}: Props) {
  const [schedule, setSchedule] = useState<FestivalSchedule>(initialSchedule);
  const [isPending, startTransition] = useTransition();
  const [savedMessage, setSavedMessage] = useState<string | null>(null);

  function updateCategory(category: keyof FestivalSchedule, entries: ScheduleEntry[]) {
    setSavedMessage(null);
    setSchedule((prev) => ({ ...prev, [category]: entries }));
  }

  function save() {
    startTransition(async () => {
      await saveFestivalScheduleAction(festivalYearId, schedule);
      setSavedMessage("Opgeslagen");
    });
  }

  return (
    <Card className="border-primary/20 bg-primary/[0.03]">
      <CardHeader className="flex-row items-center justify-between">
        <CardTitle className="flex items-center gap-2 text-base">
          <Calendar className="size-4 text-primary" />
          Festivalplanning
        </CardTitle>
        <div className="flex items-center gap-2">
          {savedMessage && (
            <span className="flex items-center gap-1 text-sm text-emerald-600 dark:text-emerald-400">
              <Check className="size-3.5" />
              {savedMessage}
            </span>
          )}
          {hasApplicableFields && onApply && (
            <Button type="button" variant="outline" size="sm" onClick={() => onApply(schedule)}>
              <Wand2 className="size-3.5" />
              Toepassen in dit formulier
            </Button>
          )}
          <Button type="button" size="sm" disabled={isPending} onClick={save}>
            {isPending && <Loader2 className="size-3.5 animate-spin" />}
            Opslaan
          </Button>
        </div>
      </CardHeader>
      <CardContent>
        <p className="mb-3 text-sm text-muted-foreground">
          Vul deze data en tijden één keer in — ze worden voor alle vergunningformulieren van dit
          festivaljaar hergebruikt.
        </p>
        <div className="grid gap-4 sm:grid-cols-2">
          {(Object.keys(scheduleCategoryLabels) as (keyof FestivalSchedule)[]).map((category) => (
            <ScheduleCategoryEditor
              key={category}
              label={scheduleCategoryLabels[category]}
              entries={schedule[category]}
              onChange={(entries) => updateCategory(category, entries)}
            />
          ))}
        </div>
      </CardContent>
    </Card>
  );
}

function ScheduleCategoryEditor({
  label,
  entries,
  onChange,
}: {
  label: string;
  entries: ScheduleEntry[];
  onChange: (entries: ScheduleEntry[]) => void;
}) {
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-border/60 bg-card p-3">
      <Label className="text-xs font-semibold text-muted-foreground uppercase">{label}</Label>
      {entries.map((entry, index) => (
        <div key={index} className="flex items-center gap-1.5">
          <Input
            type="date"
            value={entry.date}
            onChange={(e) => {
              const next = entries.slice();
              next[index] = { ...next[index], date: e.target.value };
              onChange(next);
            }}
            className="h-8 flex-1 text-xs"
          />
          <Input
            type="time"
            value={entry.start}
            onChange={(e) => {
              const next = entries.slice();
              next[index] = { ...next[index], start: e.target.value };
              onChange(next);
            }}
            className="h-8 w-24 text-xs"
          />
          <span className="text-xs text-muted-foreground">–</span>
          <Input
            type="time"
            value={entry.end}
            onChange={(e) => {
              const next = entries.slice();
              next[index] = { ...next[index], end: e.target.value };
              onChange(next);
            }}
            className="h-8 w-24 text-xs"
          />
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            onClick={() => onChange(entries.filter((_, i) => i !== index))}
          >
            <Trash2 className="size-3.5 text-destructive" />
          </Button>
        </div>
      ))}
      <Button
        type="button"
        variant="outline"
        size="xs"
        className="w-fit"
        onClick={() => onChange([...entries, { date: "", start: "", end: "" }])}
      >
        <Plus className="size-3" />
        Toevoegen
      </Button>
    </div>
  );
}

export { emptySchedule };
