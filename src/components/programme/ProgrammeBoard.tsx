"use client";

import { useMemo, useState, useTransition } from "react";
import {
  AlertTriangle,
  CalendarX2,
  Copy,
  GanttChartSquare,
  List,
  Loader2,
  Pencil,
  Plus,
  X,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { EmptyState } from "@/components/common/EmptyState";
import { ActDialog } from "@/components/programme/ActDialog";
import {
  ACT_STATUSES,
  actStatusMeta,
  formatSlot,
  slotRange,
  sortKey,
} from "@/lib/programme/constants";
import type { ActDTO, StageDTO } from "@/lib/programme/dto";
import { formatDate, formatEuro } from "@/lib/format";
import {
  addStageAction,
  copyActsFromYearAction,
  deleteStageAction,
  renameStageAction,
  setActStatusAction,
} from "@/app/(app)/festivals/[festivalId]/[year]/programma/actions";

const stageLabel = (stages: StageDTO[], id: string | null) =>
  stages.find((s) => s.id === id)?.name ?? "Nog geen podium";

// Acts on the same stage and day whose time slots overlap (declined acts and
// ideas without a time don't count).
function findConflicts(acts: ActDTO[]): Set<string> {
  const conflicts = new Set<string>();
  const active = acts.filter((a) => a.date && a.startTime && a.status !== "declined");
  for (let i = 0; i < active.length; i += 1) {
    for (let j = i + 1; j < active.length; j += 1) {
      const a = active[i];
      const b = active[j];
      if (a.date !== b.date || a.stageId !== b.stageId || !a.stageId) continue;
      const ra = slotRange(a.startTime, a.endTime);
      const rb = slotRange(b.startTime, b.endTime);
      if (ra && rb && ra[0] < rb[1] && rb[0] < ra[1]) {
        conflicts.add(a.id);
        conflicts.add(b.id);
      }
    }
  }
  return conflicts;
}

export function ProgrammeBoard({
  festivalYearId,
  stages,
  acts,
  eventDays,
  copyFrom,
}: {
  festivalYearId: string;
  stages: StageDTO[];
  acts: ActDTO[];
  eventDays: string[];
  copyFrom: { id: string; year: number } | null;
}) {
  const [view, setView] = useState<"list" | "timeline">("list");
  const [stageFilter, setStageFilter] = useState("");
  const [editing, setEditing] = useState<ActDTO | null>(null);
  const [defaultDate, setDefaultDate] = useState<string | undefined>();
  const [open, setOpen] = useState(false);
  const [openCount, setOpenCount] = useState(0);
  const [isPending, startTransition] = useTransition();

  const conflicts = useMemo(() => findConflicts(acts), [acts]);
  const visible = acts.filter((a) => !stageFilter || a.stageId === stageFilter);

  const dates = [...new Set(visible.map((a) => a.date).filter((d): d is string => Boolean(d)))].sort();
  const undated = visible.filter((a) => !a.date);

  function openDialog(act: ActDTO | null, date?: string) {
    setEditing(act);
    setDefaultDate(date);
    setOpenCount((n) => n + 1);
    setOpen(true);
  }

  return (
    <div className="flex flex-col gap-5">
      <StageBar festivalYearId={festivalYearId} stages={stages} />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex rounded-lg bg-muted p-1 text-xs font-medium">
            {(
              [
                ["list", "Lijst", List],
                ["timeline", "Tijdlijn", GanttChartSquare],
              ] as const
            ).map(([value, label, Icon]) => (
              <button
                key={value}
                type="button"
                onClick={() => setView(value)}
                className={cn(
                  "flex items-center gap-1.5 rounded-md px-2.5 py-1 transition-colors",
                  view === value ? "bg-background shadow-sm" : "text-muted-foreground hover:text-foreground"
                )}
              >
                <Icon className="size-3.5" />
                {label}
              </button>
            ))}
          </div>
          {stages.length > 1 && (
            <div className="flex flex-wrap gap-1">
              <FilterChip active={!stageFilter} onClick={() => setStageFilter("")}>
                Alle podia
              </FilterChip>
              {stages.map((s) => (
                <FilterChip key={s.id} active={stageFilter === s.id} onClick={() => setStageFilter(s.id)}>
                  {s.name}
                </FilterChip>
              ))}
            </div>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {acts.length === 0 && copyFrom && (
            <Button
              type="button"
              variant="outline"
              disabled={isPending}
              onClick={() => startTransition(() => copyActsFromYearAction(festivalYearId, copyFrom.id))}
            >
              {isPending ? <Loader2 className="animate-spin" /> : <Copy />}
              Artiesten van {copyFrom.year} overnemen
            </Button>
          )}
          <Button type="button" onClick={() => openDialog(null)}>
            <Plus />
            Act toevoegen
          </Button>
        </div>
      </div>

      {conflicts.size > 0 && (
        <p className="flex items-center gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300">
          <AlertTriangle className="size-4 shrink-0" />
          {conflicts.size} acts overlappen met een andere act op hetzelfde podium.
        </p>
      )}

      {acts.length === 0 ? (
        <EmptyState>
          Nog geen programma. Voeg je eerste act toe
          {copyFrom ? ` of begin met de artiesten van ${copyFrom.year}` : ""}.
        </EmptyState>
      ) : (
        <div className="flex flex-col gap-6">
          {dates.map((date) => {
            const dayActs = visible
              .filter((a) => a.date === date)
              .sort((a, b) => sortKey(a.startTime) - sortKey(b.startTime));
            return (
              <section key={date} className="flex flex-col gap-2">
                <div className="flex items-center justify-between">
                  <h2 className="text-lg font-medium">{formatDate(`${date}T00:00:00.000Z`)}</h2>
                  <Button type="button" variant="ghost" size="sm" onClick={() => openDialog(null, date)}>
                    <Plus />
                    Act op deze dag
                  </Button>
                </div>
                {view === "list" ? (
                  <ActList
                    acts={dayActs}
                    stages={stages}
                    conflicts={conflicts}
                    onOpen={(act) => openDialog(act)}
                  />
                ) : (
                  <DayTimeline acts={dayActs} stages={stages} conflicts={conflicts} onOpen={(act) => openDialog(act)} />
                )}
              </section>
            );
          })}

          {undated.length > 0 && (
            <section className="flex flex-col gap-2">
              <h2 className="flex items-center gap-2 text-lg font-medium">
                <CalendarX2 className="size-4 text-muted-foreground" />
                Nog niet ingepland
              </h2>
              <ActList acts={undated} stages={stages} conflicts={conflicts} onOpen={(act) => openDialog(act)} />
            </section>
          )}
        </div>
      )}

      <ActDialog
        key={openCount}
        festivalYearId={festivalYearId}
        act={editing}
        stages={stages}
        eventDays={eventDays}
        defaultDate={defaultDate}
        open={open}
        onOpenChange={setOpen}
      />
    </div>
  );
}

function FilterChip({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
        active ? "border-primary bg-primary text-primary-foreground" : "hover:bg-muted"
      )}
    >
      {children}
    </button>
  );
}

function ActStatusSelect({ act }: { act: ActDTO }) {
  const [isPending, startTransition] = useTransition();
  return (
    <select
      value={act.status}
      disabled={isPending}
      aria-label="Status"
      onChange={(e) => startTransition(() => setActStatusAction(act.id, e.target.value))}
      className={cn(
        "h-6 cursor-pointer rounded-full border px-2 text-xs font-medium outline-none focus-visible:ring-2 focus-visible:ring-ring/50 disabled:opacity-60",
        actStatusMeta[act.status].badgeClass
      )}
    >
      {ACT_STATUSES.map((s) => (
        <option key={s} value={s}>
          {actStatusMeta[s].label}
        </option>
      ))}
    </select>
  );
}

function ActList({
  acts,
  stages,
  conflicts,
  onOpen,
}: {
  acts: ActDTO[];
  stages: StageDTO[];
  conflicts: Set<string>;
  onOpen: (act: ActDTO) => void;
}) {
  return (
    <div className="flex flex-col divide-y divide-border/60 overflow-hidden rounded-xl border border-border/60 bg-card">
      {acts.map((act) => (
        <div key={act.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
          <div className="w-32 shrink-0 text-sm tabular-nums text-muted-foreground">
            {formatSlot(act.startTime, act.endTime)}
          </div>
          <button type="button" onClick={() => onOpen(act)} className="min-w-0 flex-1 basis-48 text-left">
            <span
              className={cn(
                "block truncate text-sm font-medium",
                act.status === "declined" && "text-muted-foreground line-through"
              )}
            >
              {act.name}
            </span>
            <span className="text-xs text-muted-foreground">
              {stageLabel(stages, act.stageId)}
              {act.contactName && ` · ${act.contactName}`}
            </span>
          </button>
          {conflicts.has(act.id) && (
            <span
              className="inline-flex items-center gap-1 text-xs font-medium text-amber-600 dark:text-amber-400"
              title="Overlapt met een andere act op dit podium"
            >
              <AlertTriangle className="size-3.5" />
              Overlap
            </span>
          )}
          {act.feeCents != null && (
            <span className="text-sm tabular-nums text-muted-foreground">{formatEuro(act.feeCents)}</span>
          )}
          <ActStatusSelect act={act} />
          <Button type="button" variant="ghost" size="icon-sm" title="Bewerken" onClick={() => onOpen(act)}>
            <Pencil />
          </Button>
        </div>
      ))}
    </div>
  );
}

const PX_PER_MINUTE = 1.1;

function DayTimeline({
  acts,
  stages,
  conflicts,
  onOpen,
}: {
  acts: ActDTO[];
  stages: StageDTO[];
  conflicts: Set<string>;
  onOpen: (act: ActDTO) => void;
}) {
  const placed = acts
    .filter((a) => a.startTime && a.status !== "declined")
    .map((act) => ({ act, range: slotRange(act.startTime, act.endTime)! }));
  const unplaced = acts.filter((a) => !a.startTime || a.status === "declined");

  if (placed.length === 0) {
    return <ActList acts={acts} stages={stages} conflicts={conflicts} onOpen={onOpen} />;
  }

  const startMin = Math.floor(Math.min(...placed.map((p) => p.range[0])) / 60) * 60;
  const endMin = Math.ceil(Math.max(...placed.map((p) => p.range[1])) / 60) * 60;
  const hours = Array.from({ length: (endMin - startMin) / 60 + 1 }, (_, i) => startMin / 60 + i);

  const columns: { id: string | null; name: string }[] = stages
    .filter((s) => placed.some((p) => p.act.stageId === s.id))
    .map((s) => ({ id: s.id, name: s.name }));
  if (placed.some((p) => !p.act.stageId)) columns.push({ id: null, name: "Nog geen podium" });

  return (
    <div className="flex flex-col gap-2">
      <div className="overflow-x-auto rounded-xl border border-border/60 bg-card">
        <div className="flex min-w-fit">
          <div className="sticky left-0 z-10 w-14 shrink-0 border-r border-border/60 bg-card">
            <div className="h-9 border-b border-border/60" />
            <div className="relative" style={{ height: (endMin - startMin) * PX_PER_MINUTE }}>
              {hours.map((hour) => (
                <span
                  key={hour}
                  className="absolute right-2 -translate-y-1/2 text-[0.65rem] tabular-nums text-muted-foreground"
                  style={{ top: (hour * 60 - startMin) * PX_PER_MINUTE }}
                >
                  {String(hour % 24).padStart(2, "0")}:00
                </span>
              ))}
            </div>
          </div>
          {columns.map((column) => (
            <div key={column.id ?? "none"} className="w-48 shrink-0 border-r border-border/60 last:border-r-0">
              <div className="flex h-9 items-center border-b border-border/60 px-3 text-sm font-medium">
                {column.name}
              </div>
              <div className="relative" style={{ height: (endMin - startMin) * PX_PER_MINUTE }}>
                {hours.map((hour) => (
                  <div
                    key={hour}
                    className="absolute inset-x-0 border-t border-dashed border-border/50"
                    style={{ top: (hour * 60 - startMin) * PX_PER_MINUTE }}
                  />
                ))}
                {placed
                  .filter((p) => p.act.stageId === column.id)
                  .map(({ act, range }) => (
                    <button
                      key={act.id}
                      type="button"
                      onClick={() => onOpen(act)}
                      title={`${act.name} · ${formatSlot(act.startTime, act.endTime)}`}
                      className={cn(
                        "absolute inset-x-1 overflow-hidden rounded-md border px-2 py-1 text-left text-xs shadow-sm transition-shadow hover:shadow-md",
                        actStatusMeta[act.status].blockClass,
                        conflicts.has(act.id) && "ring-2 ring-amber-500"
                      )}
                      style={{
                        top: (range[0] - startMin) * PX_PER_MINUTE,
                        height: Math.max(24, (range[1] - range[0]) * PX_PER_MINUTE - 2),
                      }}
                    >
                      <span className="block truncate font-semibold">{act.name}</span>
                      <span className="block truncate opacity-80">{formatSlot(act.startTime, act.endTime)}</span>
                    </button>
                  ))}
              </div>
            </div>
          ))}
        </div>
      </div>
      {unplaced.length > 0 && (
        <p className="text-xs text-muted-foreground">
          Niet in de tijdlijn (geen tijd of afgevallen): {unplaced.map((a) => a.name).join(", ")}
        </p>
      )}
    </div>
  );
}

function StageBar({ festivalYearId, stages }: { festivalYearId: string; stages: StageDTO[] }) {
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();

  function add() {
    if (!name.trim()) return;
    setError(null);
    startTransition(async () => {
      const result = await addStageAction(festivalYearId, name);
      if ("error" in result) setError(result.error);
      else setName("");
    });
  }

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-xl border border-border/60 bg-card px-4 py-3">
      <span className="text-sm font-medium">Podia</span>
      {stages.map((stage) => (
        <StageChip key={`${stage.id}-${stage.name}`} stage={stage} />
      ))}
      <Input
        value={name}
        onChange={(e) => setName(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") add();
        }}
        placeholder={stages.length === 0 ? "Bijv. Hoofdpodium" : "Nieuw podium"}
        className="h-7 w-40"
        aria-label="Nieuw podium"
      />
      <Button type="button" size="sm" variant="outline" disabled={isPending || !name.trim()} onClick={add}>
        <Plus />
        Podium
      </Button>
      {error && <span className="text-xs text-destructive">{error}</span>}
    </div>
  );
}

function StageChip({ stage }: { stage: StageDTO }) {
  const [name, setName] = useState(stage.name);
  const [isPending, startTransition] = useTransition();
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-accent pr-1 pl-3 text-accent-foreground">
      <input
        value={name}
        disabled={isPending}
        aria-label="Naam podium"
        size={Math.max(6, name.length)}
        onChange={(e) => setName(e.target.value)}
        onBlur={() => {
          if (name.trim() && name !== stage.name) startTransition(async () => void (await renameStageAction(stage.id, name)));
          else setName(stage.name);
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
        }}
        className="bg-transparent text-xs font-medium outline-none"
      />
      <button
        type="button"
        title="Podium verwijderen (acts blijven bestaan)"
        disabled={isPending}
        onClick={() => {
          if (window.confirm(`Podium “${stage.name}” verwijderen? De acts blijven bestaan, zonder podium.`)) {
            startTransition(() => deleteStageAction(stage.id));
          }
        }}
        className="rounded-full p-1 hover:bg-background/60"
      >
        <X className="size-3" />
      </button>
    </span>
  );
}
