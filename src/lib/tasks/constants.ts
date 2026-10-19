export const TASK_STATUSES = ["open", "in_progress", "waiting", "review", "done"] as const;
export type TaskStatus = (typeof TASK_STATUSES)[number];

export function isTaskStatus(value: unknown): value is TaskStatus {
  return typeof value === "string" && (TASK_STATUSES as readonly string[]).includes(value);
}

// Statuses a person can set directly from the task list. "done" is
// deliberately missing: a task is only really finished once it is checked
// off during a meeting (see meeting page / completeTaskInMeetingAction).
export const SETTABLE_STATUSES: TaskStatus[] = ["open", "in_progress", "waiting", "review"];

export const taskStatusMeta: Record<
  TaskStatus,
  { label: string; hint: string; badgeClass: string; dotClass: string }
> = {
  open: {
    label: "Open",
    hint: "Nog niet gestart",
    badgeClass: "border-border bg-muted/60 text-muted-foreground",
    dotClass: "bg-slate-400",
  },
  in_progress: {
    label: "Bezig",
    hint: "Er wordt aan gewerkt",
    badgeClass:
      "border-sky-200 bg-sky-50 text-sky-700 dark:border-sky-500/30 dark:bg-sky-500/10 dark:text-sky-400",
    dotClass: "bg-sky-500",
  },
  waiting: {
    label: "Wacht op iets",
    hint: "Geblokkeerd of wacht op anderen",
    badgeClass:
      "border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-400",
    dotClass: "bg-amber-500",
  },
  review: {
    label: "Klaar – te bespreken",
    hint: "Uitgevoerd, wacht op afvinken in de vergadering",
    badgeClass:
      "border-violet-200 bg-violet-50 text-violet-700 dark:border-violet-500/30 dark:bg-violet-500/10 dark:text-violet-400",
    dotClass: "bg-violet-500",
  },
  done: {
    label: "Afgerond",
    hint: "Afgevinkt in een vergadering",
    badgeClass:
      "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-400",
    dotClass: "bg-emerald-500",
  },
};

// Tailwind needs literal class names, hence the explicit table.
export const CATEGORY_COLORS = {
  slate: "bg-slate-100 text-slate-700 dark:bg-slate-500/15 dark:text-slate-300",
  rose: "bg-rose-100 text-rose-700 dark:bg-rose-500/15 dark:text-rose-300",
  amber: "bg-amber-100 text-amber-800 dark:bg-amber-500/15 dark:text-amber-300",
  emerald: "bg-emerald-100 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300",
  sky: "bg-sky-100 text-sky-700 dark:bg-sky-500/15 dark:text-sky-300",
  violet: "bg-violet-100 text-violet-700 dark:bg-violet-500/15 dark:text-violet-300",
  fuchsia: "bg-fuchsia-100 text-fuchsia-700 dark:bg-fuchsia-500/15 dark:text-fuchsia-300",
  orange: "bg-orange-100 text-orange-700 dark:bg-orange-500/15 dark:text-orange-300",
  teal: "bg-teal-100 text-teal-700 dark:bg-teal-500/15 dark:text-teal-300",
} as const;

export type CategoryColor = keyof typeof CATEGORY_COLORS;

export function categoryColorClass(color: string | null | undefined): string {
  return CATEGORY_COLORS[(color as CategoryColor) ?? "slate"] ?? CATEGORY_COLORS.slate;
}

export const DEFAULT_CATEGORIES: { name: string; color: CategoryColor }[] = [
  { name: "Programma & artiesten", color: "fuchsia" },
  { name: "Techniek & productie", color: "sky" },
  { name: "Catering & horeca", color: "amber" },
  { name: "Vergunningen & veiligheid", color: "rose" },
  { name: "Marketing & tickets", color: "violet" },
  { name: "Financiën & sponsoring", color: "emerald" },
  { name: "Vrijwilligers", color: "orange" },
  { name: "Locatie & terrein", color: "teal" },
  { name: "Overig", color: "slate" },
];

export const SUPPLIER_CATEGORIES = [
  { value: "sound-light", label: "Geluid & licht" },
  { value: "stage", label: "Podium & tenten" },
  { value: "catering", label: "Catering & horeca" },
  { value: "sanitary", label: "Sanitair" },
  { value: "security", label: "Beveiliging" },
  { value: "medical", label: "EHBO & medisch" },
  { value: "power", label: "Stroom & aggregaten" },
  { value: "fencing", label: "Hekwerk & afzetting" },
  { value: "artists", label: "Artiesten & boekers" },
  { value: "marketing", label: "Drukwerk & marketing" },
  { value: "transport", label: "Transport & materiaal" },
  { value: "other", label: "Overig" },
] as const;

export function supplierCategoryLabel(value: string): string {
  return SUPPLIER_CATEGORIES.find((c) => c.value === value)?.label ?? "Overig";
}

export const QUOTE_STATUSES = ["requested", "received", "accepted", "rejected"] as const;
export type QuoteStatus = (typeof QUOTE_STATUSES)[number];

export const quoteStatusMeta: Record<QuoteStatus, { label: string; badgeClass: string }> = {
  requested: {
    label: "Aangevraagd",
    badgeClass: "border-border bg-muted/60 text-muted-foreground",
  },
  received: {
    label: "Ontvangen",
    badgeClass:
      "border-sky-200 bg-sky-50 text-sky-700 dark:border-sky-500/30 dark:bg-sky-500/10 dark:text-sky-400",
  },
  accepted: {
    label: "Akkoord",
    badgeClass:
      "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-400",
  },
  rejected: {
    label: "Afgewezen",
    badgeClass:
      "border-rose-200 bg-rose-50 text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-400",
  },
};

export function isQuoteStatus(value: unknown): value is QuoteStatus {
  return typeof value === "string" && (QUOTE_STATUSES as readonly string[]).includes(value);
}
