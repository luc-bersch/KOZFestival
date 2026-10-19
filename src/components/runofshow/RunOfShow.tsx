"use client";

import { useState, useTransition } from "react";
import { Download, Loader2, Pencil, Plus, Printer } from "lucide-react";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/common/EmptyState";
import { MemberAvatar } from "@/components/common/MemberAvatar";
import { RunItemDialog } from "@/components/runofshow/RunItemDialog";
import { categoryColorClass } from "@/lib/tasks/constants";
import { formatSlot, runKind, sortKey } from "@/lib/programme/constants";
import type { RunItemDTO } from "@/lib/programme/dto";
import type { MemberDTO } from "@/lib/tasks/dto";
import { cn } from "@/lib/utils";
import { formatDate } from "@/lib/format";
import { importProgrammeAction } from "@/app/(app)/festivals/[festivalId]/[year]/draaiboek/actions";

export interface RunDay {
  date: string; // yyyy-mm-dd
  labels: string[]; // e.g. "Opbouw", "Evenement"
}

export function RunOfShow({
  festivalYearId,
  festivalName,
  year,
  days,
  items,
  members,
  importableCount,
}: {
  festivalYearId: string;
  festivalName: string;
  year: number;
  days: RunDay[];
  items: RunItemDTO[];
  members: MemberDTO[];
  importableCount: number;
}) {
  const [editing, setEditing] = useState<RunItemDTO | null>(null);
  const [defaultDate, setDefaultDate] = useState<string | undefined>();
  const [open, setOpen] = useState(false);
  const [openCount, setOpenCount] = useState(0);
  const [imported, setImported] = useState<number | null>(null);
  const [isPending, startTransition] = useTransition();

  function openDialog(item: RunItemDTO | null, date?: string) {
    setEditing(item);
    setDefaultDate(date);
    setOpenCount((n) => n + 1);
    setOpen(true);
  }

  function importProgramme() {
    startTransition(async () => {
      const result = await importProgrammeAction(festivalYearId);
      setImported(result.imported);
    });
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3 print:hidden">
        <div className="flex flex-wrap items-center gap-2">
          {importableCount > 0 && (
            <Button type="button" variant="outline" disabled={isPending} onClick={importProgramme}>
              {isPending ? <Loader2 className="animate-spin" /> : <Download />}
              Programma overnemen ({importableCount})
            </Button>
          )}
          {imported !== null && (
            <span className="text-sm text-emerald-600 dark:text-emerald-400">
              {imported} {imported === 1 ? "act" : "acts"} overgenomen
            </span>
          )}
        </div>
        <div className="flex gap-2">
          <Button type="button" variant="outline" onClick={() => window.print()}>
            <Printer />
            Afdrukken
          </Button>
          <Button type="button" onClick={() => openDialog(null, days[0]?.date)}>
            <Plus />
            Onderdeel toevoegen
          </Button>
        </div>
      </div>

      <h2 className="hidden text-xl font-semibold print:block">
        Draaiboek {festivalName} {year}
      </h2>

      {days.length === 0 ? (
        <EmptyState>
          Er zijn nog geen dagen. Vul eerst de data in bij Festivalgegevens (opbouw, evenement, afbouw) —
          die verschijnen hier vanzelf als dagen.
        </EmptyState>
      ) : (
        days.map((day) => {
          const dayItems = items
            .filter((i) => i.date === day.date)
            .sort((a, b) => sortKey(a.time) - sortKey(b.time));
          return (
            <section key={day.date} className="flex flex-col gap-2 break-inside-avoid">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <h2 className="text-lg font-medium">{formatDate(`${day.date}T00:00:00.000Z`)}</h2>
                  {day.labels.length > 0 && (
                    <p className="text-xs text-muted-foreground">{day.labels.join(" · ")}</p>
                  )}
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="print:hidden"
                  onClick={() => openDialog(null, day.date)}
                >
                  <Plus />
                  Toevoegen
                </Button>
              </div>
              {dayItems.length === 0 ? (
                <p className="rounded-xl border border-dashed border-border/60 px-4 py-4 text-sm text-muted-foreground">
                  Nog niets gepland voor deze dag.
                </p>
              ) : (
                <div className="flex flex-col divide-y divide-border/60 overflow-hidden rounded-xl border border-border/60 bg-card">
                  {dayItems.map((item) => {
                    const kind = runKind(item.kind);
                    const who = members.find((m) => m.id === item.responsibleId);
                    return (
                      <div key={item.id} className="flex flex-wrap items-start gap-x-4 gap-y-2 px-4 py-3">
                        <div className="w-28 shrink-0 pt-0.5 text-sm font-medium tabular-nums">
                          {formatSlot(item.time, item.endTime).replace("tijd nog onbekend", "–")}
                        </div>
                        <div className="min-w-0 flex-1 basis-52">
                          <p className="text-sm font-medium">{item.title}</p>
                          {item.description && (
                            <p className="mt-0.5 text-sm whitespace-pre-wrap text-muted-foreground">
                              {item.description}
                            </p>
                          )}
                        </div>
                        <span
                          className={cn(
                            "inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium",
                            categoryColorClass(kind.color)
                          )}
                        >
                          {kind.label}
                        </span>
                        <span className="inline-flex w-36 items-center gap-1.5 text-xs text-muted-foreground">
                          {who ? (
                            <>
                              <MemberAvatar name={who.name} />
                              {who.name}
                            </>
                          ) : (
                            "–"
                          )}
                        </span>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon-sm"
                          title="Bewerken"
                          className="print:hidden"
                          onClick={() => openDialog(item)}
                        >
                          <Pencil />
                        </Button>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          );
        })
      )}

      <RunItemDialog
        key={openCount}
        festivalYearId={festivalYearId}
        item={editing}
        members={members}
        defaultDate={defaultDate}
        open={open}
        onOpenChange={setOpen}
      />
    </div>
  );
}
