// Festival-wide data that is entered once and reused by every module
// (currently: the permit forms). Two layers:
//  - FestivalProfile: who the organizer is. Same every year.
//  - YearDetails: what's special about one edition (location, size, ...).
// The dates/times live next to this in FestivalYear.schedule.

export interface FestivalProfile {
  organizerName: string;
  address: string;
  postcodeCity: string;
  contactName: string;
  phone: string;
  email: string;
  kvk: string;
  kvkBranch: string;
}

export interface YearDetails {
  locationName: string;
  locationAddress: string;
  areaM2: string;
  expectedVisitors: string;
  peakVisitors: string;
  description: string;
  eventContactName: string;
  eventContactPhone: string;
  eventContactEmail: string;
}

export const emptyProfile = (): FestivalProfile => ({
  organizerName: "",
  address: "",
  postcodeCity: "",
  contactName: "",
  phone: "",
  email: "",
  kvk: "",
  kvkBranch: "",
});

export const emptyYearDetails = (): YearDetails => ({
  locationName: "",
  locationAddress: "",
  areaM2: "",
  expectedVisitors: "",
  peakVisitors: "",
  description: "",
  eventContactName: "",
  eventContactPhone: "",
  eventContactEmail: "",
});

function mergeStrings<T extends object>(base: T, value: unknown): T {
  if (typeof value !== "object" || value === null) return base;
  const source = value as Record<string, unknown>;
  const result = { ...base } as Record<string, string>;
  for (const key of Object.keys(base)) {
    const candidate = source[key];
    if (typeof candidate === "string") result[key] = candidate;
  }
  return result as T;
}

export function parseProfile(value: unknown): FestivalProfile {
  return mergeStrings(emptyProfile(), value);
}

export function parseYearDetails(value: unknown): YearDetails {
  return mergeStrings(emptyYearDetails(), value);
}

export const profileLabels: Record<keyof FestivalProfile, string> = {
  organizerName: "Naam organisatie / stichting",
  address: "Adres",
  postcodeCity: "Postcode en woonplaats",
  contactName: "Contactpersoon",
  phone: "Telefoonnummer",
  email: "E-mailadres",
  kvk: "KvK-nummer",
  kvkBranch: "Vestigingsnummer KvK",
};

export const yearDetailLabels: Record<keyof YearDetails, string> = {
  locationName: "Naam locatie",
  locationAddress: "Adres locatie",
  areaM2: "Oppervlakte terrein",
  expectedVisitors: "Verwacht aantal bezoekers (totaal)",
  peakVisitors: "Aantal bezoekers op piekmoment",
  description: "Omschrijving van het evenement",
  eventContactName: "Contactpersoon tijdens het evenement",
  eventContactPhone: "Telefoonnummer tijdens het evenement",
  eventContactEmail: "E-mailadres tijdens het evenement",
};
