/* Pure helpers for the Induction pages (no React), so unit tests can load them directly. */

import type { InductionAssignmentStatus, InductionBatch, InductionFormQuestion, MyInductionSummary } from "@/lib/types";

export const INDUCTION_HOME = "/lnd/induction";

/* The main page lists induction cards only. Each induction's own Assessment and Feedback Form are tabs inside it. */
export type MainTab = "inductions";
export type DetailTab = "batches" | "employees" | "assessment" | "feedback" | "records";
export type RecordsTab = "assessment" | "feedback";

export const DETAIL_TABS: [DetailTab, string][] = [
  ["batches", "Batches"],
  ["employees", "Employees"],
  ["assessment", "Assessment"],
  ["feedback", "Feedback Form"],
  ["records", "Records"],
];

export const RECORD_TABS: [RecordsTab, string][] = [
  ["assessment", "Assessment Records"],
  ["feedback", "Feedback Form Records"],
];

export const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

export const asDetailTab = (value: string | null): DetailTab => (value === "employees" || value === "assessment" || value === "feedback" || value === "records" ? value : "batches");
export const asRecordsTab = (value: string | null): RecordsTab => (value === "feedback" ? "feedback" : "assessment");

/** The main Induction page, with its card search kept. */
export function inductionHref(q?: string | null): string {
  const params = new URLSearchParams();
  if (q?.trim()) params.set("q", q.trim());
  const query = params.toString();
  return query ? `${INDUCTION_HOME}?${query}` : INDUCTION_HOME;
}

/** A selected induction, on a tab. `q` carries the main page's card search for Back to Induction. */
export function inductionDetailHref(id: string, tab: DetailTab = "batches", extra: Record<string, string | null | undefined> = {}): string {
  const params = new URLSearchParams();
  if (tab !== "batches") params.set("tab", tab);
  for (const [key, value] of Object.entries(extra)) if (value) params.set(key, value);
  const query = params.toString();
  return `${INDUCTION_HOME}/${id}${query ? `?${query}` : ""}`;
}

/** Manage Questions for one induction's paper. */
export function inductionQuestionsHref(id: string): string {
  return `${INDUCTION_HOME}/${encodeURIComponent(id)}/questions`;
}

export const STATUS_TONE: Record<InductionAssignmentStatus | "NOT_ASSIGNED", string> = {
  ASSIGNED: "info",
  IN_PROGRESS: "info",
  FEEDBACK_PENDING: "warning",
  COMPLETED: "success",
  NOT_ASSIGNED: "info",
};

export const STATUS_LABEL: Record<InductionAssignmentStatus | "NOT_ASSIGNED", string> = {
  ASSIGNED: "Assigned",
  IN_PROGRESS: "In progress",
  FEEDBACK_PENDING: "Feedback pending",
  COMPLETED: "Completed",
  NOT_ASSIGNED: "Not assigned",
};

export const STATUS_FILTERS: { value: string; label: string }[] = [
  { value: "ASSIGNED", label: "Assigned" },
  { value: "IN_PROGRESS", label: "In progress" },
  { value: "FEEDBACK_PENDING", label: "Feedback pending" },
  { value: "COMPLETED", label: "Completed" },
];

export const RESULT_FILTERS = [
  { value: "PASSED", label: "Passed" },
  { value: "NOT_PASSED", label: "Not passed" },
];

export const CONTROL_LABEL: Record<"STARS" | "SCALE", string> = { STARS: "1–5 stars", SCALE: "Very Poor … Excellent" };

/** "November 2026" choices present in these batches, newest first, as "2026-11". */
export function monthOptions(batches: Pick<InductionBatch, "year" | "month">[]): { value: string; label: string }[] {
  const seen = new Map<string, string>();
  for (const b of [...batches].sort((x, y) => y.year - x.year || y.month - x.month)) seen.set(`${b.year}-${String(b.month).padStart(2, "0")}`, `${MONTHS[b.month - 1]} ${b.year}`);
  return [...seen].map(([value, label]) => ({ value, label }));
}

export function parseMonth(value: string | null | undefined): { year: number; month: number } | null {
  const match = /^(\d{4})-(\d{2})$/.exec(value ?? "");
  if (!match) return null;
  const month = Number(match[2]);
  return month >= 1 && month <= 12 ? { year: Number(match[1]), month } : null;
}

/** The batches of a month ("2026-11"), or all of them. */
export function batchesInMonth<T extends Pick<InductionBatch, "year" | "month">>(batches: T[], month: string | null | undefined): T[] {
  const parsed = parseMonth(month);
  return parsed ? batches.filter((b) => b.year === parsed.year && b.month === parsed.month) : batches;
}

/** A batch filter that no longer fits the chosen month is cleared, so the list never shows an impossible filter. */
export function keepBatch(batchId: string, batches: Pick<InductionBatch, "id" | "year" | "month">[], month: string): string {
  return batchId && batchesInMonth(batches, month).some((b) => b.id === batchId) ? batchId : "";
}

export interface RecordFilterState {
  q: string;
  month: string;
  batch: string;
  department: string;
  status: string;
  result: string;
  sort: string;
  direction: "asc" | "desc";
  page: number;
  size: number;
}

export const DEFAULT_FILTERS: RecordFilterState = { q: "", month: "", batch: "", department: "", status: "", result: "", sort: "", direction: "asc", page: 1, size: 20 };

/** The server query for a records tab. Every filter is applied by the server, scoped to the induction. */
export function recordQuery(f: RecordFilterState, kind: RecordsTab): Record<string, string> {
  const out: Record<string, string> = { page: String(f.page), page_size: String(f.size) };
  const month = parseMonth(f.month);
  if (f.q.trim()) out.q = f.q.trim();
  if (month) {
    out.year = String(month.year);
    out.month = String(month.month);
  }
  if (f.batch) out.batch_id = f.batch;
  if (f.department) out.department_id = f.department;
  if (kind === "assessment" && f.status) out.status = f.status;
  if (kind === "assessment" && f.result) out.result = f.result;
  if (f.sort) {
    out.sort = f.sort;
    out.direction = f.direction;
  }
  return out;
}

/** The same filters for an export, without paging: every matching record is exported. */
export function exportFilters(f: RecordFilterState, kind: RecordsTab): Record<string, string> {
  const { page: _page, page_size: _size, ...rest } = recordQuery(f, kind);
  return rest;
}

/** The filters kept in the address, so Back from a record detail and a reload return to the same list. */
export function filtersFromParams(params: { get(name: string): string | null }): RecordFilterState {
  const n = (v: string | null, fallback: number) => (v && /^\d+$/.test(v) ? Math.max(1, Number(v)) : fallback);
  return {
    q: params.get("q") ?? "",
    month: parseMonth(params.get("month")) ? (params.get("month") as string) : "",
    batch: params.get("batch") ?? "",
    department: params.get("department") ?? "",
    status: params.get("status") ?? "",
    result: params.get("result") ?? "",
    sort: params.get("sort") ?? "",
    direction: params.get("direction") === "desc" ? "desc" : "asc",
    page: n(params.get("page"), 1),
    size: [10, 20, 50, 100].includes(Number(params.get("size"))) ? Number(params.get("size")) : 20,
  };
}

export function filtersToParams(f: RecordFilterState): Record<string, string | null> {
  return {
    q: f.q.trim() || null,
    month: f.month || null,
    batch: f.batch || null,
    department: f.department || null,
    status: f.status || null,
    result: f.result || null,
    sort: f.sort || null,
    direction: f.sort && f.direction === "desc" ? "desc" : null,
    page: f.page > 1 ? String(f.page) : null,
    size: f.size !== 20 ? String(f.size) : null,
  };
}

export function minutes(seconds: number | null | undefined): string {
  if (!seconds) return "—";
  const m = Math.round(seconds / 60);
  return `${m} min`;
}

export function percentShown(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : `${value}%`;
}

/* ---------- An employee's several inductions (1 Dec 2026) ---------- */

export const INDUCTION_GATE = "/induction";
export const INDUCTION_RESULT = "/induction/result";

/** The result page of one induction. Without an ID it shows the induction whose feedback is owed now. */
export function inductionResultHref(assignmentId?: string | null): string {
  return assignmentId ? `${INDUCTION_RESULT}?assignment=${encodeURIComponent(assignmentId)}` : INDUCTION_RESULT;
}

/** The employee's other unfinished inductions after this one, in the order they are taken (the server's order). */
export function remainingInductions(inductions: Pick<MyInductionSummary, "assignment_id" | "status" | "induction">[], currentId: string | null | undefined): string[] {
  return inductions.filter((i) => i.assignment_id !== currentId && i.status !== "COMPLETED").map((i) => i.induction.name);
}

/** "IT Induction", "IT Induction and HR Induction", "A, B and C". */
export function joinNames(names: string[]): string {
  if (names.length <= 1) return names[0] ?? "";
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** The line shown when more than one induction is waiting, or null for a single one. */
export function pendingNote(pending: number, current: string, remaining: string[]): string | null {
  if (pending <= 1 || !remaining.length) return null;
  return `You have ${pending} inductions to complete. ${current} comes first, then ${joinNames(remaining)}. Each has its own assessment and feedback form.`;
}

/** What an employee's induction shows in their list: its assessment state, from the attempt. */
export function assessmentLabel(attempt: MyInductionSummary["attempt"]): string {
  if (!attempt) return "Not started";
  if (attempt.result_status === "PASSED") return "Passed";
  if (attempt.result_status === "NOT_PASSED") return "Not passed";
  return "In progress";
}

/* ---------- The Induction Feedback Form (30 Nov 2026; induction only) ---------- */

export const MAX_SIGNATURE = 120;
export const FORM_DESCRIPTION = "When you submit this form, it will not automatically collect your details like name and email address unless you provide it yourself.";
export const ACKNOWLEDGEMENT = "I confirm that this feedback reflects my induction experience.";

export interface InductionFormQuestionView {
  key: string;
  text: string;
  section: string;
  options: { value: number; label: string }[];
  stars: boolean;
  low_label: string;
  high_label: string;
}

export interface InductionFormView {
  /** The employee's induction assignment the form is for (absent in L&D's preview). */
  assignment_id?: string;
  induction_name: string;
  questions: InductionFormQuestionView[];
  comment_enabled: boolean;
  comment_label: string | null;
  /** The server's wording; the same text is used when absent (the L&D preview). */
  description?: string;
  acknowledgement?: string;
}

// The server's scale (shared with Training), so the preview reads exactly as employees and stored answers do.
const SCALE = [
  [1, "Very Poor"],
  [2, "Poor"],
  [3, "Neutral"],
  [4, "Good"],
  [5, "Excellent"],
] as const;

/** The shape the employee receives, built locally for L&D's preview of a configured form. */
export function previewQuestions(questions: InductionFormQuestion[]): InductionFormQuestionView[] {
  return questions.map((q) => {
    const stars = q.control === "STARS";
    const options = stars ? [1, 2, 3, 4, 5].map((n) => ({ value: n, label: `${n} star${n === 1 ? "" : "s"}` })) : SCALE.map(([value, label]) => ({ value, label }));
    return { key: q.key, text: q.text, section: q.section, options, stars, low_label: options[0].label, high_label: options[4].label };
  });
}

/** The full name typed for the e-signature, with surrounding and repeated spaces removed. */
export function cleanName(value: string): string {
  return value.split(/\s+/).filter(Boolean).join(" ");
}

/** A typed name: letters of any script (with their combining marks) and single spaces, apostrophes, hyphens or
    full stops, as "Aarav Sharma", "Anne-Marie O'Neil" or "J. R. Rao". The server applies the same rule. */
export function isTypedName(value: string): boolean {
  const name = cleanName(value);
  if (name.length < 2 || name.length > MAX_SIGNATURE) return false;
  return /^\p{L}\p{M}*(?:(?:\. |[ '.-])?\p{L}\p{M}*)*\.?$/u.test(name) && (name.match(/\p{L}/gu)?.length ?? 0) >= 2;
}

/** What still blocks submission, in the order the form is filled, or null when it can be sent. */
export function missingStep(state: { questions: number; rated: number; acknowledged: boolean; signing: boolean; name: string }): string | null {
  if (state.rated < state.questions) return `Please rate all ${state.questions} questions.`;
  if (!state.acknowledged) return "Confirm that this feedback reflects your induction experience.";
  if (!state.signing || !cleanName(state.name)) return "Select E-sign and type your full name to sign the form.";
  if (!isTypedName(state.name)) return `Type your full name using letters only (2–${MAX_SIGNATURE} characters).`;
  return null;
}
