// Date/money helpers. Dates are stored as "floating" values: the wall-clock
// time the user typed is kept as if it were UTC, and always displayed with
// timeZone "UTC". That keeps a meeting at 19:30 at 19:30 regardless of the
// server's timezone or daylight saving changes.

const LOCALE = "nl-NL";

export function formatEuro(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return "–";
  return new Intl.NumberFormat(LOCALE, {
    style: "currency",
    currency: "EUR",
    minimumFractionDigits: cents % 100 === 0 ? 0 : 2,
  }).format(cents / 100);
}

export function euroToCents(value: string): number {
  const normalized = value.replace(/[^0-9,.-]/g, "").replace(/\.(?=\d{3}(\D|$))/g, "").replace(",", ".");
  const parsed = Number.parseFloat(normalized);
  return Number.isFinite(parsed) ? Math.round(parsed * 100) : 0;
}

export function centsToInput(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return "";
  return (cents / 100).toFixed(2).replace(".", ",");
}

export function formatDate(value: Date | string | null | undefined): string {
  if (!value) return "–";
  return new Intl.DateTimeFormat(LOCALE, {
    weekday: "short",
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(value));
}

export function formatDateShort(value: Date | string | null | undefined): string {
  if (!value) return "–";
  return new Intl.DateTimeFormat(LOCALE, {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(value));
}

export function formatDayMonth(value: Date | string | null | undefined): string {
  if (!value) return "–";
  return new Intl.DateTimeFormat(LOCALE, {
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  }).format(new Date(value));
}

export function formatTime(value: Date | string | null | undefined): string {
  if (!value) return "";
  return new Intl.DateTimeFormat(LOCALE, {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "UTC",
  }).format(new Date(value));
}

export function formatDateTime(value: Date | string | null | undefined): string {
  if (!value) return "–";
  return `${formatDate(value)} · ${formatTime(value)}`;
}

// <input type="date"> value (yyyy-mm-dd) for a stored floating date.
export function toDateInput(value: Date | string | null | undefined): string {
  if (!value) return "";
  return new Date(value).toISOString().slice(0, 10);
}

// <input type="datetime-local"> value (yyyy-mm-ddThh:mm).
export function toDateTimeInput(value: Date | string | null | undefined): string {
  if (!value) return "";
  return new Date(value).toISOString().slice(0, 16);
}

export function parseDateInput(value: FormDataEntryValue | string | null | undefined): Date | null {
  if (typeof value !== "string" || !value) return null;
  const date = new Date(`${value.slice(0, 10)}T00:00:00.000Z`);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function parseDateTimeInput(value: FormDataEntryValue | string | null | undefined): Date | null {
  if (typeof value !== "string" || !value) return null;
  const date = new Date(`${value.slice(0, 16)}:00.000Z`);
  return Number.isNaN(date.getTime()) ? null : date;
}

// "Now" as a floating Amsterdam wall-clock value, comparable with stored dates.
export function nowFloating(): Date {
  const parts = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Europe/Amsterdam",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(new Date());
  return new Date(`${parts.replace(" ", "T")}.000Z`);
}

export function todayFloating(): Date {
  const now = nowFloating();
  return new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()));
}

const DAY_MS = 24 * 60 * 60 * 1000;

export function daysFromToday(value: Date | string): number {
  const date = new Date(value);
  const day = Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate());
  return Math.round((day - todayFloating().getTime()) / DAY_MS);
}

export function relativeDays(value: Date | string | null | undefined): string {
  if (!value) return "";
  const days = daysFromToday(value);
  if (days === 0) return "vandaag";
  if (days === 1) return "morgen";
  if (days === -1) return "gisteren";
  if (days > 0) return `over ${days} dagen`;
  return `${Math.abs(days)} dagen geleden`;
}
