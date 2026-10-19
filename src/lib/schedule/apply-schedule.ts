import type { FieldNode, ScheduleRole } from "@/lib/templates/types";
import type { FestivalSchedule, ScheduleEntry } from "@/lib/schedule/types";

function entriesFor(schedule: FestivalSchedule, role: ScheduleRole): ScheduleEntry[] {
  switch (role) {
    case "event":
      return schedule.eventDays;
    case "buildup":
      return schedule.buildupDays;
    case "breakdown":
      return schedule.breakdownDays;
    case "soundcheck":
      return schedule.soundcheck;
    case "eventBuildupBreakdown":
      return [
        ...schedule.eventDays.map((e) => ({ ...e, label: "Datum" })),
        ...schedule.buildupDays.map((e) => ({ ...e, label: "Datum opbouwen" })),
        ...schedule.breakdownDays.map((e) => ({ ...e, label: "Datum afbreken" })),
      ];
    case "buildupBreakdown":
      return [
        ...schedule.buildupDays.map((e) => ({ ...e, label: "Opbouw" })),
        ...schedule.breakdownDays.map((e) => ({ ...e, label: "Afbraak" })),
      ];
    default:
      return [];
  }
}

// Builds table rows for a schedule-tagged table field, matching whatever
// columns that specific table declares (every template so far names its
// date/time columns from the same small vocabulary, so this works without
// per-template special-casing).
function buildTableRows(
  columns: { key: string }[],
  entries: (ScheduleEntry & { label?: string })[]
): Record<string, string>[] {
  const columnKeys = new Set(columns.map((c) => c.key));
  return entries.map((entry) => {
    const row: Record<string, string> = {};
    for (const key of columnKeys) {
      if (key === "van") row[key] = entry.start;
      else if (key === "tot") row[key] = entry.end;
      else if (key === "datum") row[key] = entry.date;
      else if (key === "dag" || key === "omschrijving" || key === "straatnaam") {
        row[key] = entry.label ?? "";
      } else {
        row[key] = "";
      }
    }
    return row;
  });
}

function formatEntriesAsText(entries: (ScheduleEntry & { label?: string })[]): string {
  return entries
    .map((e) => `${e.label ? `${e.label}: ` : ""}${e.date} van ${e.start} tot ${e.end}`.trim())
    .join("\n");
}

// Returns the value to set for a schedule-tagged field, or undefined if
// the field isn't tagged or there's nothing to fill in yet.
export function applyScheduleToField(
  field: FieldNode,
  schedule: FestivalSchedule
): Record<string, string>[] | string | undefined {
  if (!("scheduleRole" in field) || !field.scheduleRole) return undefined;

  const entries = entriesFor(schedule, field.scheduleRole);
  if (entries.length === 0) return undefined;

  if (field.type === "table") {
    return buildTableRows(field.columns, entries);
  }
  if (field.type === "textarea") {
    return formatEntriesAsText(entries);
  }
  return undefined;
}
