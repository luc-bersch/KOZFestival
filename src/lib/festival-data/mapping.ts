import type { FestivalProfile, YearDetails } from "@/lib/festival-data/types";
import type { FestivalSchedule } from "@/lib/schedule/types";
import { applyScheduleToField } from "@/lib/schedule/apply-schedule";
import {
  collectFieldKeys,
  collectScheduleFields,
  type TemplateStructure,
} from "@/lib/templates/types";
import type { SubmissionAnswers } from "@/lib/templates/answers";

// Which piece of festival-wide data a permit field is filled from.
export type DataSourceKey =
  | "organizer.name"
  | "organizer.address"
  | "organizer.postcodeCity"
  | "organizer.contactName"
  | "organizer.phone"
  | "organizer.email"
  | "organizer.kvk"
  | "organizer.kvkBranch"
  | "event.name"
  | "event.location"
  | "event.locationAddress"
  | "event.area"
  | "event.description"
  | "event.contactName"
  | "event.contactPhone"
  | "event.contactEmail"
  | "event.expectedVisitors"
  | "event.peakVisitors";

export const dataSourceLabels: Record<DataSourceKey, string> = {
  "organizer.name": "Organisatie",
  "organizer.address": "Adres organisatie",
  "organizer.postcodeCity": "Postcode en woonplaats",
  "organizer.contactName": "Contactpersoon",
  "organizer.phone": "Telefoonnummer",
  "organizer.email": "E-mailadres",
  "organizer.kvk": "KvK-nummer",
  "organizer.kvkBranch": "Vestigingsnummer",
  "event.name": "Naam evenement",
  "event.location": "Locatie",
  "event.locationAddress": "Adres locatie",
  "event.area": "Oppervlakte",
  "event.description": "Omschrijving",
  "event.contactName": "Contactpersoon tijdens evenement",
  "event.contactPhone": "Telefoon tijdens evenement",
  "event.contactEmail": "E-mail tijdens evenement",
  "event.expectedVisitors": "Verwacht aantal bezoekers",
  "event.peakVisitors": "Bezoekers op piekmoment",
};

// Mapping lives here (per formKey + stable field key) rather than inside the
// stored templates, so it keeps working when a new official revision of a
// form is uploaded and its field keys are carried over.
export const PERMIT_FIELD_SOURCES: Record<string, Record<string, DataSourceKey>> = {
  evenementenvergunning: {
    "aanvrager-naam": "organizer.name",
    "aanvrager-adres": "organizer.address",
    "aanvrager-postcode-woonplaats": "organizer.postcodeCity",
    "aanvrager-contactpersoon": "organizer.contactName",
    "aanvrager-telefoonnummer": "organizer.phone",
    "aanvrager-email": "organizer.email",
    "aanvrager-vestigingsnummer-kvk": "organizer.kvkBranch",
    "evenement-naam": "event.name",
    "evenement-locatie": "event.location",
    "evenement-oppervlakte": "event.area",
    "evenement-contactpersoon": "event.contactName",
    "evenement-telefoonnummer": "event.contactPhone",
    "evenement-omschrijving": "event.description",
  },
  "model-c-alcoholwet": {
    "bedrijf-kvk-nummer": "organizer.kvk",
    "bedrijf-vestigingsnummer": "organizer.kvkBranch",
    "bedrijf-naam": "organizer.name",
    "bedrijf-adres": "organizer.address",
    "bedrijf-postcode-woonplaats": "organizer.postcodeCity",
    "bedrijf-contactpersoon": "organizer.contactName",
    "bedrijf-telefoonnummer": "organizer.phone",
    "bedrijf-email": "organizer.email",
    "locatie-adres": "event.locationAddress",
    "locatie-gelegenheid-omschrijving": "event.description",
  },
  veiligheidsplan: {
    "org-naam": "organizer.name",
    "org-adres": "organizer.address",
    "org-postcode-woonplaats": "organizer.postcodeCity",
    "org-contact-naam": "event.contactName",
    "org-contact-telefoonnummer": "event.contactPhone",
    "org-contact-email": "event.contactEmail",
    "activiteit-omschrijving": "event.description",
    "publiek-totaal-bezoekers": "event.expectedVisitors",
    "publiek-piekmoment": "event.peakVisitors",
    "ruimtelijk-locatie": "event.location",
  },
};

export type DataValues = Partial<Record<DataSourceKey, string>>;

export function buildDataValues(input: {
  festivalName: string;
  year: number;
  profile: FestivalProfile;
  details: YearDetails;
}): DataValues {
  const { profile, details } = input;
  const values: DataValues = {
    "organizer.name": profile.organizerName,
    "organizer.address": profile.address,
    "organizer.postcodeCity": profile.postcodeCity,
    "organizer.contactName": profile.contactName,
    "organizer.phone": profile.phone,
    "organizer.email": profile.email,
    "organizer.kvk": profile.kvk,
    "organizer.kvkBranch": profile.kvkBranch,
    "event.name": `${input.festivalName} ${input.year}`,
    "event.location": [details.locationName, details.locationAddress].filter(Boolean).join(", "),
    "event.locationAddress": details.locationAddress,
    "event.area": details.areaM2,
    "event.description": details.description,
    "event.contactName": details.eventContactName || profile.contactName,
    "event.contactPhone": details.eventContactPhone || profile.phone,
    "event.contactEmail": details.eventContactEmail || profile.email,
    "event.expectedVisitors": details.expectedVisitors,
    "event.peakVisitors": details.peakVisitors,
  };
  for (const key of Object.keys(values) as DataSourceKey[]) {
    if (!values[key]?.trim()) delete values[key];
  }
  return values;
}

// The fields of this form that can be filled from festival data, limited to
// keys that actually exist in the current template version.
export function fieldSourcesForForm(
  formKey: string,
  structure: TemplateStructure
): Record<string, DataSourceKey> {
  const mapping = PERMIT_FIELD_SOURCES[formKey] ?? {};
  const keys = collectFieldKeys(structure);
  return Object.fromEntries(Object.entries(mapping).filter(([key]) => keys.has(key)));
}

// Pure so it can run both on the server (when a submission is first created)
// and in the wizard (the "fill from festival data" button).
export function applyFestivalData(input: {
  structure: TemplateStructure;
  fieldSources: Record<string, DataSourceKey>;
  values: DataValues;
  schedule: FestivalSchedule;
  answers: SubmissionAnswers;
}): { answers: SubmissionAnswers; filled: string[] } {
  const fields = { ...input.answers.fields };
  const filled: string[] = [];

  for (const field of collectScheduleFields(input.structure)) {
    const value = applyScheduleToField(field, input.schedule);
    if (value !== undefined) {
      fields[field.key] = value;
      filled.push(field.key);
    }
  }

  for (const [fieldKey, source] of Object.entries(input.fieldSources)) {
    const value = input.values[source];
    if (value) {
      fields[fieldKey] = value;
      filled.push(fieldKey);
    }
  }

  return { answers: { ...input.answers, fields }, filled };
}
