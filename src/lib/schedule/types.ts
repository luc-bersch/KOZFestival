// Shared event/buildup/breakdown/soundcheck schedule for a festival year.
// Filled in once and reused across every form for that year (see
// ScheduleCard + apply-schedule.ts), rather than re-typing the same
// dates into each form's own date/time fields.

export interface ScheduleEntry {
  date: string;
  start: string;
  end: string;
}

export interface FestivalSchedule {
  eventDays: ScheduleEntry[];
  buildupDays: ScheduleEntry[];
  breakdownDays: ScheduleEntry[];
  soundcheck: ScheduleEntry[];
}

export function emptySchedule(): FestivalSchedule {
  return { eventDays: [], buildupDays: [], breakdownDays: [], soundcheck: [] };
}

export function isFestivalSchedule(value: unknown): value is FestivalSchedule {
  return (
    typeof value === "object" &&
    value !== null &&
    "eventDays" in value &&
    "buildupDays" in value &&
    "breakdownDays" in value &&
    "soundcheck" in value
  );
}

export const scheduleCategoryLabels: Record<keyof FestivalSchedule, string> = {
  eventDays: "Evenementdagen",
  buildupDays: "Opbouw",
  breakdownDays: "Afbraak",
  soundcheck: "Soundcheck",
};
