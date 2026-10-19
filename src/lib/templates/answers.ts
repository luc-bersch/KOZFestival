// Shape of Submission.answers.

export interface CustomChapter {
  id: string;
  title: string;
  content: string;
}

export interface SubmissionAnswers {
  // Keyed by field key. Value shape depends on the field type:
  // text/textarea/date/time/choice(single) -> string
  // choice(multiple) -> string[]
  // checkbox -> boolean
  // attachment -> file asset id (string) | null
  // table -> Record<string, string>[] (one object per row, keyed by column key)
  // repeatableSection -> Record<string, string>[] (one object per instance, keyed by sub-field key)
  fields: Record<string, unknown>;
  // Organizer-added content beyond the template, appended at the end of
  // the exported document (see plan: "always possible to enhance the
  // format with extra chapters ... and also appendices").
  customChapters: CustomChapter[];
}

export function emptyAnswers(): SubmissionAnswers {
  return { fields: {}, customChapters: [] };
}

export function isSubmissionAnswers(value: unknown): value is SubmissionAnswers {
  return (
    typeof value === "object" &&
    value !== null &&
    "fields" in value &&
    "customChapters" in value
  );
}
