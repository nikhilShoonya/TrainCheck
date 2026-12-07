/* Question pool readiness, as reported by GET /admin/trainings/{id}/question-pool.
   Counts always come from the backend; this file only compares them with what L&D is typing.
   The backend re-validates every save, so nothing here can bypass the rules. */

export type Difficulty = "EASY" | "MEDIUM" | "HARD";
export const DIFFICULTIES: Difficulty[] = ["EASY", "MEDIUM", "HARD"];
export const DIFFICULTY_LABEL: Record<Difficulty, string> = { EASY: "Easy", MEDIUM: "Medium", HARD: "Hard" };

export interface DifficultyGap {
  difficulty: Difficulty;
  available: number;
  required: number;
  shortfall: number;
}

export interface PoolReport {
  training_id: string;
  /** The test this pool is for. Questions imported for the other test are never counted. */
  assessment_type: "PRE_TEST" | "POST_TEST";
  linked_total: number;
  active: number;
  inactive: number;
  missing_answer_key: number;
  missing_answer_key_codes: string[];
  insufficient_options: number;
  insufficient_options_codes: string[];
  eligible: number;
  eligible_by_difficulty: Record<Difficulty, number>;
  /** Eligible through a link made before test types existed; such questions count for both tests. */
  eligible_unclassified?: number;
  /** Linked to this training only for the other test type. */
  other_test_type?: number;
  suggested_question_count: number;
  required: number | null;
  shortfall: number | null;
  difficulty_mix: Record<Difficulty, number> | null;
  mix_total: number | null;
  difficulty_shortfalls: DifficultyGap[];
  reason: string | null;
  reasons?: string[];
  ready: boolean | null;
  /** The training draws each employee's questions only from their own department. */
  department_wise?: boolean;
  /** One department's pool (department-wise trainings): its department, or null for employees without one. */
  department_id?: string | null;
  department_name?: string | null;
  /** A department-wise training's summary: one pool per relevant department. */
  departments?: PoolReport[];
  /** Active questions linked for this test with no department: never drawn while department-wise is on. */
  without_department?: number;
  short_departments?: string[];
  ready_departments?: string[];
}

/** The rule shown wherever L&D switches department-wise questions on or reads its pools. */
export const DEPARTMENT_WISE_RULE =
  "Each employee's pre-test, post-test and retakes draw only from questions of the employee's own department that are linked to this training for that test and are Active. " +
  "Questions of other departments, and questions without a department, are never used. If a department has too few questions, only that department's employees are held; other departments are not affected. Employees without a department cannot start.";

/** Whether the report is a department-wise training's summary with one pool per department. */
export function isDepartmentWise(report: PoolReport): boolean {
  return Array.isArray(report.departments);
}

export const SUGGESTED_MAX_QUESTIONS = 10;

/** An existing admin-configured value always wins and is never reduced.
 *  Otherwise suggest min(10, eligible). With no eligible questions there is no sensible default. */
export function defaultQuestionsPerAttempt(configured: number | null | undefined, eligible: number): number | null {
  if (configured) return configured;
  return eligible > 0 ? Math.min(SUGGESTED_MAX_QUESTIONS, eligible) : null;
}

export interface PlanCheck {
  shortfall: number;
  mixTotal: number | null;
  mixMismatch: boolean;
  gaps: DifficultyGap[];
  ready: boolean;
}

/** Compares a planned configuration with the backend's counts. Difficulty is checked only when a mix is set. */
export function checkPlan(report: PoolReport, count: number | null, mix: Record<Difficulty, number> | null): PlanCheck {
  if (isDepartmentWise(report)) {
    // Each department is checked on its own (departmentChecks). A short department never blocks saving: it holds only
    // that department's employees. Only a mix that does not add up blocks the form.
    const mixTotal = mix ? DIFFICULTIES.reduce((sum, d) => sum + (mix[d] || 0), 0) : null;
    const mixMismatch = mix !== null && count !== null && mixTotal !== count;
    return { shortfall: 0, mixTotal, mixMismatch, gaps: [], ready: Boolean(count) && !mixMismatch };
  }
  const shortfall = count ? Math.max(0, count - report.eligible) : 0;
  const mixTotal = mix ? DIFFICULTIES.reduce((sum, d) => sum + (mix[d] || 0), 0) : null;
  const gaps = mix
    ? DIFFICULTIES.filter((d) => (mix[d] || 0) > report.eligible_by_difficulty[d]).map((d) => ({ difficulty: d, available: report.eligible_by_difficulty[d], required: mix[d], shortfall: mix[d] - report.eligible_by_difficulty[d] }))
    : [];
  const mixMismatch = mix !== null && count !== null && mixTotal !== count;
  return { shortfall, mixTotal, mixMismatch, gaps, ready: Boolean(count) && shortfall === 0 && !mixMismatch && gaps.length === 0 };
}

export interface DepartmentCheck {
  name: string;
  eligible: number;
  byDifficulty: Record<Difficulty, number>;
  shortfall: number;
  gaps: DifficultyGap[];
  noDepartment: boolean;
  ready: boolean;
}

/** Each department's pool compared with the planned count and mix, in the backend's order. */
export function departmentChecks(report: PoolReport, count: number | null, mix: Record<Difficulty, number> | null): DepartmentCheck[] {
  return (report.departments ?? []).map((d) => {
    const noDepartment = !d.department_id;
    const plan = checkPlan({ ...d, departments: undefined }, count, mix);
    const name = d.department_name ?? "Employees without a department";
    return { name, eligible: d.eligible, byDifficulty: d.eligible_by_difficulty, shortfall: plan.shortfall, gaps: plan.gaps, noDepartment, ready: !noDepartment && Boolean(count) && plan.shortfall === 0 && plan.gaps.length === 0 };
  });
}

/** One department's status in words. */
export function departmentStatus(check: DepartmentCheck): string {
  if (check.noDepartment) return "No department recorded: these employees cannot start until one is set";
  if (check.ready) return "Ready";
  const parts: string[] = [];
  if (check.shortfall) parts.push(`${check.shortfall} more question${check.shortfall === 1 ? "" : "s"} needed`);
  for (const gap of check.gaps) parts.push(`${DIFFICULTY_LABEL[gap.difficulty]} short by ${gap.shortfall}`);
  return parts.join("; ") || "Not ready";
}

const plural = (n: number, noun: string) => `${n} ${noun}${n === 1 ? "" : "s"}`;

/** The plain-language sentence from the brief, e.g.
 *  "Sales has 8 eligible active questions, but your assessment requires 10. Please add 2 more questions or reduce questions per attempt to 8." */
export function shortfallSentence(title: string, eligible: number, required: number): string {
  if (eligible === 0) return `${title} has no eligible active questions, but your assessment requires ${required}. Please add or import at least ${plural(required, "question")} for this training.`;
  return `${title} has ${plural(eligible, "eligible active question")}, but your assessment requires ${required}. Please add ${required - eligible} more ${required - eligible === 1 ? "question" : "questions"} or reduce questions per attempt to ${eligible}.`;
}

/** Why questions linked to the training are not counted. Empty when nothing is excluded. */
export function exclusionNotes(report: PoolReport): string[] {
  const notes: string[] = [];
  const codes = (list: string[], total: number) => (list.length ? ` (${list.join(", ")}${total > list.length ? ", …" : ""})` : "");
  if (report.inactive) notes.push(`${plural(report.inactive, "inactive question")} not counted`);
  if (report.missing_answer_key) notes.push(`${plural(report.missing_answer_key, "question")} without a correct answer${codes(report.missing_answer_key_codes, report.missing_answer_key)}`);
  if (report.insufficient_options) notes.push(`${plural(report.insufficient_options, "question")} with fewer than 2 options${codes(report.insufficient_options_codes, report.insufficient_options)}`);
  if (report.other_test_type) notes.push(`${plural(report.other_test_type, "question")} imported for the ${report.assessment_type === "PRE_TEST" ? "post-test" : "pre-test"} only`);
  return notes;
}

/** A summary of a saved configuration's problem, for places other than the settings form. */
export function describePool(report: PoolReport, title: string): string {
  if (report.reason === "NOT_CONFIGURED") return `No assessment is configured yet. ${title} has ${plural(report.eligible, "eligible active question")}.`;
  if (isDepartmentWise(report)) {
    const short = departmentChecks(report, report.required, report.difficulty_mix).filter((d) => !d.ready);
    const parts = short.map((d) => (d.noDepartment ? "Some assigned employees have no department and cannot start." : `${d.name}: ${d.eligible} of ${report.required} questions${d.gaps.length ? `, ${departmentStatus(d)}` : ""}. Only ${d.name} employees are held.`));
    if (report.mix_total !== null && report.required !== null && report.mix_total !== report.required) parts.unshift(`The difficulty counts total ${report.mix_total}, but questions per attempt is ${report.required}.`);
    return parts.join(" ") || "Every department's question pool satisfies this assessment.";
  }
  const parts: string[] = [];
  if (report.required !== null && report.shortfall) parts.push(shortfallSentence(title, report.eligible, report.required));
  if (report.mix_total !== null && report.required !== null && report.mix_total !== report.required) parts.push(`The difficulty counts total ${report.mix_total}, but questions per attempt is ${report.required}.`);
  for (const gap of report.difficulty_shortfalls) parts.push(`${DIFFICULTY_LABEL[gap.difficulty]}: ${gap.available} available, ${gap.required} required.`);
  return parts.join(" ") || "The question pool satisfies this assessment.";
}
