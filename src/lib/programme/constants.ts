export const ACT_STATUSES = ["idea", "requested", "confirmed", "contracted", "declined"] as const;
export type ActStatus = (typeof ACT_STATUSES)[number];

export function isActStatus(value: unknown): value is ActStatus {
  return typeof value === "string" && (ACT_STATUSES as readonly string[]).includes(value);
}

export const actStatusMeta: Record<
  ActStatus,
  { label: string; badgeClass: string; blockClass: string }
> = {
  idea: {
    label: "Idee",
    badgeClass: "border-border bg-muted/60 text-muted-foreground",
    blockClass: "border-slate-300 bg-slate-100 text-slate-700 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200",
  },
  requested: {
    label: "Aangevraagd",
    badgeClass:
      "border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-400",
    blockClass: "border-amber-300 bg-amber-100 text-amber-900 dark:border-amber-500/50 dark:bg-amber-500/20 dark:text-amber-100",
  },
  confirmed: {
    label: "Bevestigd",
    badgeClass:
      "border-sky-200 bg-sky-50 text-sky-700 dark:border-sky-500/30 dark:bg-sky-500/10 dark:text-sky-400",
    blockClass: "border-sky-300 bg-sky-100 text-sky-900 dark:border-sky-500/50 dark:bg-sky-500/20 dark:text-sky-100",
  },
  contracted: {
    label: "Gecontracteerd",
    badgeClass:
      "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-400",
    blockClass: "border-emerald-300 bg-emerald-100 text-emerald-900 dark:border-emerald-500/50 dark:bg-emerald-500/20 dark:text-emerald-100",
  },
  declined: {
    label: "Afgevallen",
    badgeClass:
      "border-rose-200 bg-rose-50 text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-400",
    blockClass: "border-rose-200 bg-rose-50 text-rose-700 line-through opacity-70 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300",
  },
};

// Acts that are (nearly) certain to happen: their fee counts as a cost.
export const COMMITTED_ACT_STATUSES: ActStatus[] = ["confirmed", "contracted"];

export const RUN_KINDS = [
  { value: "buildup", label: "Opbouw", color: "amber" },
  { value: "program", label: "Programma", color: "fuchsia" },
  { value: "logistics", label: "Logistiek", color: "sky" },
  { value: "safety", label: "Veiligheid", color: "rose" },
  { value: "catering", label: "Catering", color: "orange" },
  { value: "breakdown", label: "Afbouw", color: "teal" },
  { value: "other", label: "Overig", color: "slate" },
] as const;

export function runKind(value: string) {
  return RUN_KINDS.find((k) => k.value === value) ?? RUN_KINDS[RUN_KINDS.length - 1];
}

// --- Time helpers ----------------------------------------------------------
// Slots are "HH:MM" strings that belong to a festival day. Times before 06:00
// are treated as "after midnight", so a 00:30 set sorts after the 23:00 one
// of the same day.

function toMinutes(time: string): number {
  const [h, m] = time.split(":").map(Number);
  return (h || 0) * 60 + (m || 0);
}

export function slotRange(start: string, end: string): [number, number] | null {
  if (!/^\d{1,2}:\d{2}$/.test(start)) return null;
  let s = toMinutes(start);
  if (s < 360) s += 1440;
  let e = /^\d{1,2}:\d{2}$/.test(end) ? toMinutes(end) : s + 60;
  if (e < 360) e += 1440;
  if (e <= s) e += 1440;
  return [s, e];
}

export function sortKey(start: string): number {
  return slotRange(start, "")?.[0] ?? Number.MAX_SAFE_INTEGER;
}

export function formatSlot(start: string, end: string): string {
  if (!start) return "tijd nog onbekend";
  return end ? `${start} – ${end}` : start;
}

export function isValidTime(value: string): boolean {
  return value === "" || /^([01]?\d|2[0-3]):[0-5]\d$/.test(value);
}
