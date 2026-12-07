import type { PoolReport } from "./pool";

/* Shapes returned by the backend. Status values mirror backend/app/core/enums.py and must not diverge. */

export type RoleCode = "EMPLOYEE" | "LD_ADMIN";

export interface User {
  id: string;
  employee_id: string;
  employee_code: string;
  full_name: string;
  email: string;
  department: string | null;
  function: string | null;
  location: string | null;
  grade: string | null;
  roles: RoleCode[];
  primary_role: RoleCode;
  /** Switched-off workflows the interface should hide. The server enforces them regardless. */
  features?: { behaviour: boolean; password_change?: boolean; induction?: boolean };
}

/** Why an assessment could not be scheduled or started, with what L&D should do next. */
export interface AssessmentReadiness {
  ready: boolean;
  reason: string | null;
  message: string;
  action: string | null;
}

export interface AffectedEmployee {
  employee_code: string;
  employee_name: string;
  completed_at?: string | null;
  due_at?: string | null;
}

export interface QueueItem {
  obligation_id: string;
  training_id: string;
  training_title: string;
  training_description: string | null;
  question_count: number;
  duration_seconds: number;
  pass_mark_percent: number;
  max_attempts: number;
  attempts_used: number;
  due_at: string | null;
  in_progress: boolean;
  refresher_required: boolean;
  queue_order: number;
}

export interface AccessState {
  access_status: "DASHBOARD_ALLOWED" | "ASSESSMENT_REQUIRED" | "FEEDBACK_REQUIRED" | "INDUCTION_REQUIRED" | "INDUCTION_FEEDBACK_REQUIRED";
  pending_count: number;
  next_action: string;
  queue: QueueItem[];
  /** The assessment whose required feedback is still owed (FEEDBACK_REQUIRED only). */
  feedback_due?: { attempt_id: string; obligation_id: string } | null;
  /** When the next scheduled assessment opens: the gate decision changes by itself then. */
  next_change_at?: string | null;
  /** The server's clock when this was decided, for timing next_change_at without trusting the device clock. */
  server_now?: string;
  /** A scheduled post-test opening within five minutes (DASHBOARD_ALLOWED only): its countdown opens by itself. */
  countdown?: { obligation_id: string; training_title: string; due_at: string; timezone: string | null } | null;
  /** When the next countdown begins, so an open page re-checks then (server clock). */
  countdown_starts_at?: string | null;
  /** The employee's next induction, when one is waiting: required now (INDUCTION_*), or UNAVAILABLE (not ready, never blocking). */
  induction?: InductionRequirement | null;
}

export interface InductionRequirement {
  kind: "ASSESSMENT" | "FEEDBACK" | "UNAVAILABLE";
  assignment_id: string;
  induction_id?: string;
  induction_name: string;
  attempt_id?: string | null;
  in_progress?: boolean;
  reason?: string;
  /** How many inductions are still required, this one included, and which, in the order they are taken. */
  pending?: number;
  queue?: { assignment_id: string; induction_name: string; kind: "ASSESSMENT" | "FEEDBACK" }[];
}

export interface Summary {
  assignments: number;
  employees: number;
  completed: number;
  trained_employees: number;
  assessed: number;
  passed: number;
  not_passed: number;
  not_passed_employees: number;
  needs_retraining_employees: number;
  pending_assessment: number;
  /** Completed training whose post-test has no result yet (unfinished training is not counted). */
  awaiting_assessment?: number;
  in_progress: number;
  pass_rate: number | null;
  completion_rate: number | null;
  mean_latest_score: number | null;
}

export interface TrendPoint {
  month: string;
  completion_rate: number | null;
  pass_rate: number | null;
}

export interface BehaviourMeans {
  self_mean: number | null;
  manager_mean: number | null;
  self_count: number;
  manager_count: number;
}

export interface TrainingCard {
  enrolment_id: string;
  training_id: string;
  title: string;
  category: string | null;
  description: string | null;
  trainer: string | null;
  batch: string | null;
  assigned_at: string | null;
  completed_at: string | null;
  attendance_status: string;
  result: string;
  assessment_state: string;
  first_score: number | null;
  best_score: number | null;
  latest_score: number | null;
  attempts: number;
  latest_attempt_id: string | null;
  obligation_id: string | null;
  due_at: string | null;
  /** Before completion is recorded: the earliest moment a custom-date assessment can open. */
  planned_at?: string | null;
  /** The organisation timezone for showing these moments. */
  timezone?: string | null;
  retake_pending: boolean;
  refresher_acknowledged: boolean;
  question_count: number | null;
  duration_minutes: number | null;
  pass_mark_percent: number | null;
  max_attempts: number | null;
  pre_test_available: boolean;
  pre_test_score: number | null;
  /** Whether the assessment can be entered now, by the server's rules (see backend assessment/entry.py). */
  entry_state?: "OPEN" | "IN_PROGRESS" | "NOT_YET_OPEN" | "UNAVAILABLE";
  /** Why it cannot be entered (UNAVAILABLE only), with the server's message for the employee. */
  entry_reason?: string | null;
  entry_message?: string | null;
  /** Pending-first grouping; /me/trainings is already ordered by it. */
  pending_group?: "DUE" | "UPCOMING" | "UNFINISHED" | "FINISHED";
  feedback_required?: boolean;
  materials: { id: string; kind: string; title: string; url: string }[];
  refresher_text?: string | null;
  refresher_url?: string | null;
  attempt_history?: { attempt_id: string; number: number; score: number; result: string; submitted_at: string; reason: string }[];
}

export interface AttemptQuestionView {
  attempt_question_id: string;
  position: number;
  question_text: string;
  question_type: "MCQ_SINGLE" | "MCQ_MULTIPLE" | "TRUE_FALSE" | "SCENARIO";
  topic: string;
  language: string;
  marks: number;
  options: { option_id: string; label: string; text: string }[];
  selected_option_ids: string[];
  /** The saved answer's revision, for compare-and-set saves. */
  revision?: number;
  /** The operation ID of the save that wrote the answer (tells this page's own lost save from anyone else's). */
  op_id?: string | null;
  marked_for_review: boolean;
  saved_at: string | null;
}

export interface AttemptView {
  attempt_id: string;
  obligation_id: string;
  assessment_type: "PRE_TEST" | "POST_TEST" | "INDUCTION";
  training_title: string;
  attempt_number: number;
  max_attempts: number;
  status: string;
  started_at: string;
  expires_at: string;
  server_now: string;
  remaining_seconds: number;
  violation_count: number;
  violation_limit: number;
  require_fullscreen: boolean;
  monitored: boolean;
  questions: AttemptQuestionView[];
}

export interface ResultView {
  attempt_id: string;
  obligation_id: string;
  assessment_type: "PRE_TEST" | "POST_TEST";
  training_title: string;
  attempt_status: string;
  attempt_number: number;
  max_attempts: number;
  attempts_remaining: number;
  score_percent: number;
  result_status: "PASSED" | "NOT_PASSED";
  pass_mark_percent: number;
  obtained_marks: number;
  total_marks: number;
  submitted_at: string;
  submission_reason: "MANUAL" | "TIME_EXPIRED" | "VIOLATION_LIMIT" | "TRAINING_COMPLETED";
  time_taken_seconds: number;
  question_count: number;
  answered_count: number;
  correct_count: number;
  first_score: number | null;
  best_score: number | null;
  latest_score: number | null;
  topics: { name: string; score: number | null }[];
  explanations_enabled: boolean;
  answer_review: { position: number; question_text: string; your_answer: string[]; correct_answer: string[]; is_correct: boolean; explanation: string | null }[];
  needs_retraining: boolean;
  retake_pending: boolean;
  refresher: { text: string | null; url: string | null; acknowledged: boolean } | null;
  violations: { number: number; type: string; signals: string[]; occurred_at: string }[];
  interruptions: number;
  access_state?: AccessState;
}

export interface ReviewSummary {
  review_id: string;
  reviewer_type: "SELF" | "MANAGER";
  employee_id: string;
  employee_name: string;
  employee_code: string;
  training_id: string;
  training_title: string;
  period_days: number;
  due_at: string;
  status: "NOT_DUE" | "PENDING" | "SUBMITTED" | "OVERDUE" | "CANCELLED";
  submitted_at: string | null;
  submitted_by: string | null;
  template_name: string;
}

export interface ReviewForm extends ReviewSummary {
  questions: {
    template_question_id: string;
    competency: string;
    competency_description: string | null;
    prompt: string;
    example_required: boolean;
    rating: number | null;
    example_text: string | null;
    comment_text: string | null;
  }[];
  self_assessment?: ReviewForm["questions"] | null;
}

export interface ReportData {
  code: string;
  title: string;
  description: string;
  columns: string[];
  rows: (string | number)[][];
  definitions: string[];
  /** The employee behind each row, in row order; empty for reports without one employee per row. */
  employee_ids?: string[];
  filters: Record<string, string>;
  generated_at: string;
}

export interface Scorecard {
  training: { id: string; code: string; title: string; category: string | null; trainer: string | null; owner: string | null; batches: string[]; followup_days: number[] };
  generated_at: string;
  learning: {
    state: string;
    assigned: number;
    completed: number;
    assessed: number;
    pre_test_state: string;
    pre_test_mean: number | null;
    post_test_mean: number | null;
    first_attempt_mean: number | null;
    best_score_mean: number | null;
    pass_rate: number | null;
    failed_attempts: number;
    needs_retraining: number;
    matched_pairs: number;
    learning_gain_mean: number | null;
    normalised_gain_mean: number | null;
    topics: { topic: string; score: number | null }[];
    questions: { question: string; topic: string; responses: number; correct: number; correct_percent: number | null }[];
  };
  behaviour: {
    state: string;
    self_mean: number | null;
    manager_mean: number | null;
    self_manager_gap: number | null;
    overdue: number;
    improvement_status: string;
    periods: { period_days: number; self_mean: number | null; manager_mean: number | null; self_submitted: number; manager_submitted: number; reviews_total: number; overdue: number; not_due: number }[];
    competencies: { competency: string; self_mean: number | null; manager_mean: number | null; gap: number | null }[];
  };
  interpretation: string;
}

export interface Named {
  id: string;
  name: string;
}

export interface OrgUnit {
  id: string;
  code: string;
  name: string;
  is_active: boolean;
}

export interface ConfigView {
  id: string;
  assessment_type: string;
  version: number;
  question_count: number;
  duration_minutes: number;
  pass_mark_percent: number;
  max_attempts: number;
  schedule_mode: string;
  schedule_delay_days: number;
  schedule_uses_working_days: boolean;
  /** FIXED_DATE only: the local day the assessment opens (YYYY-MM-DD, organisation timezone). */
  schedule_date: string | null;
  /** FIXED_DATE only: the local opening time (HH:MM, organisation timezone). */
  schedule_time?: string | null;
  /** FIXED_DATE only: the exact opening moment (UTC, ISO 8601). */
  schedule_at?: string | null;
  /** The organisation timezone the date and time are read in. */
  timezone?: string | null;
  difficulty_mix: Record<string, number> | null;
  show_explanations: boolean;
  shuffle_questions: boolean;
  shuffle_options: boolean;
  violation_limit: number;
  require_fullscreen: boolean;
}

export interface TrainingAdmin {
  id: string;
  training_code: string;
  title: string;
  description: string | null;
  category: string | null;
  status: "DRAFT" | "ACTIVE" | "ARCHIVED";
  owner_name: string | null;
  owner_employee_id: string | null;
  trainer_name: string | null;
  trainer_id: string | null;
  target_scope: "COMMON" | "DEPARTMENT" | "FUNCTION" | "COMBINED";
  departments: Named[];
  functions: Named[];
  competencies: Named[];
  pretest_enabled: boolean;
  /** Each employee's assessments draw only their own department's questions. Off for existing trainings. */
  department_wise_questions?: boolean;
  behaviour_enabled: boolean;
  followup_days: number[];
  item_minimum_sample: number;
  refresher_text: string | null;
  refresher_url: string | null;
  assigned_count: number;
  completed_count: number;
  /** Assigned employees who submitted the assessment (passed or failed), counted once each. */
  assessment_submitted_count?: number;
  /** Assigned employees whose latest graded assessment result is a fail. */
  assessment_failed_count?: number;
  config: ConfigView | null;
  /** The organisation timezone (working calendar). */
  timezone?: string;
  materials?: { id: string; kind: string; title: string; url: string }[];
  pre_test_config?: ConfigView | null;
  pool_problem?: PoolReport | null;
  question_pool?: PoolReport;
  /** Eligible questions for the post-test (the assessment). */
  eligible_questions: number;
  /** Eligible questions for the pre-test, which has its own pool. */
  pre_test_eligible_questions?: number;
  config_ready: boolean;
  assessment_readiness: AssessmentReadiness;
  pending_scheduling_count: number;
  unavailable_count: number;
  pending_scheduling?: AffectedEmployee[];
  unavailable_assessments?: AffectedEmployee[];
}

/* Official training feedback, with historical question keys retained for saved responses. */
export type FeedbackKey = "satisfaction" | "role_relevance" | "objectives" | "applicability" | "interaction" | "pace" | "trainer_preparation" | "trainer_organisation" | "materials" | "environment" | "logistics" | "relevance" | "clarity" | "alignment" | "fairness" | "confidence";

export interface FeedbackQuestion {
  key: FeedbackKey;
  text: string;
  section: string;
  short_label: string;
  options: { value: number; label: string }[];
  stars: boolean;
  low_label: string;
  high_label: string;
}

export interface FeedbackView {
  required: boolean;
  training_title: string;
  questions: FeedbackQuestion[];
  submitted: { ratings: Partial<Record<FeedbackKey, number>>; comment: string | null; submitted_at: string } | null;
}

export interface FeedbackAdmin {
  questions: FeedbackQuestion[];
  summary: { responses: number; trainings: number; averages: Record<FeedbackKey, number | null>; overall: number | null };
  trainings: {
    training_id: string;
    training_code: string;
    training_title: string;
    responses: number;
    averages: Record<FeedbackKey, number | null>;
    overall: number | null;
    latest_at: string;
  }[];
  responses: {
    id: string;
    employee_name: string;
    employee_code: string;
    department: string | null;
    training_id: string;
    training_title: string;
    score_percent: number | null;
    result_status: string | null;
    ratings: Partial<Record<FeedbackKey, number>>;
    average: number | null;
    comment: string | null;
    submitted_at: string;
  }[];
  training_options: Named[];
}

/* ---------- Induction (separate module; backend/app/modules/induction) ---------- */

export type InductionAssignmentStatus = "ASSIGNED" | "IN_PROGRESS" | "FEEDBACK_PENDING" | "COMPLETED";

export interface InductionBatch {
  id: string;
  label: string;
  year: number;
  month: number;
  batch_number: number;
  name: string | null;
  start_date: string | null;
}

export interface InductionBatchRow extends InductionBatch {
  members: number;
  assigned: number;
  assessment_submitted: number;
  feedback_submitted: number;
  completed: number;
  created_at: string;
}

export interface InductionCard {
  id: string;
  induction_code: string;
  name: string;
  category: string | null;
  description: string | null;
  trainer: { id: string; name: string } | null;
  status: "ACTIVE" | "ARCHIVED";
  counts: { assigned: number; completed: number; pending: number; assessment_submitted: number; batches: number; members: number } | null;
  /** This induction's own assessment and feedback form are configured, so its employees can start. */
  configuration_ready?: boolean | null;
  created_at: string;
}

export interface InductionReadiness {
  ready: boolean;
  assessment: { ready: boolean; problems: string[]; question_count: number; total_marks: number | null };
  feedback: { ready: boolean; problems: string[]; question_count: number };
}

export interface InductionSettings {
  id: string;
  version: number;
  duration_seconds: number;
  pass_mark_percent: number;
  violation_limit: number;
  require_fullscreen: boolean;
  max_attempts: 1;
  created_at: string | null;
}

export interface InductionFormQuestion {
  key: string;
  section: string;
  text: string;
  control: "STARS" | "SCALE";
}

export interface InductionForm {
  id: string;
  version: number;
  questions: InductionFormQuestion[];
  comment_enabled: boolean;
  comment_label: string | null;
  created_at: string | null;
}

/** GET /admin/inductions/{id}/configuration: one induction's own rules, feedback form and readiness. */
export interface InductionOverview {
  induction: { id: string; name: string; status: "ACTIVE" | "ARCHIVED" };
  readiness: InductionReadiness;
  settings: InductionSettings | null;
  feedback_form: InductionForm | null;
}

export interface InductionQuestion {
  id: string;
  question_code: string;
  topic: string;
  question_type: string;
  question_text: string;
  explanation: string | null;
  marks: number;
  status: "ACTIVE" | "INACTIVE";
  display_order: number;
  version: number;
  options: { id: string; text: string; is_correct: boolean }[];
  updated_at: string | null;
}

export interface InductionQuestionPreview {
  file_name?: string;
  total_rows: number;
  valid_rows: number;
  invalid_rows: number;
  duplicate_rows: number;
  conflict_rows: number;
  ready: boolean;
  created?: number;
  rows: { row: number; status: "VALID" | "INVALID" | "DUPLICATE" | "CONFLICT"; question: string; topic: string; correct: string; errors: { field: string; message: string }[] }[];
}

export interface InductionAssignmentContext {
  assignment_id: string;
  induction_id: string;
  induction_name: string;
  batch_label: string;
  status: InductionAssignmentStatus;
  status_label: string;
}

export interface InductionMember {
  employee_id: string;
  employee_code: string;
  full_name: string;
  department: string | null;
  employment_status: string;
  batch: InductionBatch;
  added_at: string;
  assignment_id: string | null;
  status: InductionAssignmentStatus | "NOT_ASSIGNED";
  status_label: string;
  assigned_at: string | null;
  /** Their assignment in this induction is in another batch (their batch place moved after assignment). */
  assigned_batch: InductionBatch | null;
  result_status: "PASSED" | "NOT_PASSED" | null;
}

/** DELETE /admin/inductions/{id}/batches/{batch}/members/{employee}. What happened to the employee's induction. */
export interface InductionMemberRemoval {
  removed: true;
  /** MEMBERSHIP_REMOVED: only the batch place. ASSIGNMENT_CANCELLED: the unstarted assignment too.
      RECORDS_KEPT: the batch place only; the submitted assessment and feedback stay in Records. */
  outcome: "MEMBERSHIP_REMOVED" | "ASSIGNMENT_CANCELLED" | "RECORDS_KEPT";
  batch: InductionBatch;
  employee: { id: string; employee_code: string; full_name: string };
}

export interface InductionEligible {
  employee_id: string;
  employee_code: string;
  full_name: string;
  department: string | null;
  in_batch: boolean;
  eligible: boolean;
  /** Only this induction counts: assignments to other inductions never make anyone ineligible. */
  state: "ELIGIBLE" | "IN_BATCH" | "ASSIGNED_HERE" | "ASSIGNED_OTHER_BATCH" | "OTHER_BATCH";
  reason: string | null;
  existing: InductionAssignmentContext | null;
}

export interface InductionAssignResult {
  batch: InductionBatch;
  assigned: { employee_id: string; employee_code: string; full_name: string }[];
  skipped: { employee_id: string; employee_code: string | null; full_name: string | null; reason: string; existing: InductionAssignmentContext | null }[];
}

export interface InductionPage<T> {
  rows: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface InductionAssessmentRecord {
  assignment_id: string;
  employee: { id: string; full_name: string; employee_code: string };
  department: string | null;
  batch: InductionBatch;
  assigned_at: string;
  assessment_status: "IN_PROGRESS" | "SUBMITTED" | "TIMED_OUT" | null;
  assessment_label: string;
  started_at: string | null;
  submitted_at: string | null;
  score_percent: number | null;
  result_status: "PASSED" | "NOT_PASSED" | null;
  feedback_status: "SUBMITTED" | "PENDING";
  feedback_submitted_at: string | null;
  status: InductionAssignmentStatus;
  status_label: string;
  completed_at: string | null;
}

export interface InductionAnswer {
  key: string;
  section: string;
  question: string;
  control: "STARS" | "SCALE";
  value: number | null;
  answer: string;
}

export interface InductionFeedbackRecord {
  feedback_id: string;
  assignment_id: string;
  employee: { id: string; full_name: string; employee_code: string };
  department: string | null;
  batch: InductionBatch;
  submitted_at: string;
  form_version: number;
  answered: number;
  average_rating: number | null;
  has_comment: boolean;
  answers: InductionAnswer[];
  comment: string | null;
  comment_label: string | null;
  acknowledged_at: string | null;
  signature_name: string | null;
  signed_at: string | null;
}

export interface InductionResultFacts {
  attempt_id: string;
  attempt_status: string;
  score_percent: number | null;
  result_status: "PASSED" | "NOT_PASSED" | null;
  pass_mark_percent: number;
  obtained_marks: number | null;
  total_marks: number | null;
  started_at: string;
  submitted_at: string | null;
  submission_reason: string | null;
  time_taken_seconds: number | null;
  question_count: number;
  answered_count: number;
  correct_count: number;
  settings_version: number | null;
  topics: { name: string; score: number | null }[];
  violations: { number: number; type: string; signals: string[]; occurred_at: string }[];
}

export interface InductionRecordDetail {
  assignment_id: string;
  induction: { id: string; name: string };
  employee: { id: string; full_name: string; employee_code: string; work_email: string; department: string | null; joining_date: string | null };
  batch: InductionBatch;
  status: InductionAssignmentStatus;
  status_label: string;
  assigned_at: string;
  completed_at: string | null;
  assessment: (Partial<InductionResultFacts> & { attempt_status: string; expires_at?: string }) | null;
  feedback: { submitted_at: string; form_version: number; answers: InductionAnswer[]; comment: string | null; comment_label: string | null; acknowledged_at: string | null; signature_name: string | null; signed_at: string | null } | null;
}

export interface InductionExportRow {
  id: string;
  record_kind: "ASSESSMENT" | "FEEDBACK";
  export_format: "CSV" | "XLSX" | "PDF";
  filters: Record<string, string>;
  row_count: number;
  file_name: string | null;
  created_at: string;
}

/** One of the employee's inductions, in the list on GET /me/induction. */
export interface MyInductionSummary {
  assignment_id: string;
  induction: { id: string; name: string; description: string | null };
  batch_label: string;
  status: InductionAssignmentStatus;
  assigned_at: string;
  completed_at: string | null;
  attempt: { id: string; status: string; result_status: "PASSED" | "NOT_PASSED" | null; submitted_at: string | null } | null;
}

/** GET /me/induction[?assignment_id=]. The top-level fields describe one induction (the one asked for, else the one
    required now); `inductions` lists every induction of the employee in the order they are taken. */
export interface MyInduction {
  assigned: boolean;
  inductions: MyInductionSummary[];
  /** How many inductions are still required, the described one included when it is. */
  pending: number;
  assignment_id?: string;
  status?: InductionAssignmentStatus;
  induction?: { id: string; name: string; description: string | null };
  assessment_title?: string;
  batch_label?: string;
  assigned_at?: string;
  completed_at?: string | null;
  ready?: boolean;
  requirement?: "ASSESSMENT" | "FEEDBACK" | "UNAVAILABLE" | null;
  facts?: { question_count: number; duration_seconds: number; pass_mark_percent: number; violation_limit: number; require_fullscreen: boolean } | null;
  attempt?: { id: string; status: string; result_status: "PASSED" | "NOT_PASSED" | null; submitted_at: string | null; expires_at: string } | null;
  active_attempt_id?: string | null;
}

export interface InductionResult extends InductionResultFacts {
  assignment_id: string;
  assessment_type: "INDUCTION";
  training_title: string;
  induction_name: string;
  batch_label: string;
  attempt_number: 1;
  max_attempts: 1;
  explanations_enabled: false;
  induction_status: InductionAssignmentStatus;
  feedback_submitted: boolean;
  feedback_submitted_at: string | null;
  completed_at: string | null;
}

export interface InductionFeedbackView {
  assignment_id: string;
  required: boolean;
  submitted: boolean;
  submitted_at: string | null;
  training_title: string;
  induction_name: string;
  /** The form's fixed wording, from the server. */
  description: string;
  acknowledgement: string;
  signature_name: string | null;
  signed_at: string | null;
  form_version: number | null;
  questions: { key: string; text: string; section: string; short_label: string; options: { value: number; label: string }[]; stars: boolean; low_label: string; high_label: string }[];
  comment_enabled: boolean;
  comment_label: string | null;
  /** Returned by POST /me/induction/feedback: the gate decision after this induction, so the page knows what is next. */
  access_state?: AccessState;
}
