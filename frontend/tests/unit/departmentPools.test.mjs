/* Department-wise questions: per-department pool checks in Assessment Configuration, and the department column and
   readiness recheck in the Import Centre. Run: npm run test:unit */
import assert from "node:assert/strict";
import { test } from "node:test";
import { DEPARTMENT_IMPORT_HELP, recheckSummary, rowDepartment } from "@/features/admin/importView";
import { checkPlan, DEPARTMENT_WISE_RULE, departmentChecks, departmentStatus, describePool, isDepartmentWise } from "@/lib/pool";

const pool = (overrides = {}) => ({
  training_id: "t1",
  assessment_type: "POST_TEST",
  linked_total: 0,
  active: 0,
  inactive: 0,
  missing_answer_key: 0,
  missing_answer_key_codes: [],
  insufficient_options: 0,
  insufficient_options_codes: [],
  eligible: 0,
  eligible_by_difficulty: { EASY: 0, MEDIUM: 0, HARD: 0 },
  suggested_question_count: 0,
  required: null,
  shortfall: null,
  difficulty_mix: null,
  mix_total: null,
  difficulty_shortfalls: [],
  reason: null,
  ready: null,
  ...overrides,
});

const department = (name, eligible, byDifficulty = { EASY: eligible, MEDIUM: 0, HARD: 0 }, id = `id-${name}`) =>
  pool({ department_wise: true, department_id: id, department_name: name, eligible, eligible_by_difficulty: byDifficulty });

const summary = (departments, required = 10, mix = null) => pool({ department_wise: true, departments, required, difficulty_mix: mix, mix_total: mix ? mix.EASY + mix.MEDIUM + mix.HARD : null });

test("a department-wise summary is recognised; a legacy pool is not", () => {
  assert.equal(isDepartmentWise(summary([department("Sales", 20)])), true);
  assert.equal(isDepartmentWise(pool({ eligible: 20 })), false);
});

test("a short department never blocks saving; only a mix that does not add up does", () => {
  const report = summary([department("Sales", 7), department("HR", 20)]);
  assert.equal(checkPlan(report, 10, null).ready, true);
  assert.equal(checkPlan(report, 10, { EASY: 4, MEDIUM: 4, HARD: 1 }).ready, false);
  assert.equal(checkPlan(report, null, null).ready, false);
});

test("each department is checked on its own count and difficulty", () => {
  const report = summary([department("Sales", 7), department("HR", 20, { EASY: 10, MEDIUM: 6, HARD: 4 }), department("IT", 12)]);
  const checks = departmentChecks(report, 10, { EASY: 4, MEDIUM: 4, HARD: 2 });
  assert.deepEqual(checks.map((c) => [c.name, c.ready]), [["Sales", false], ["HR", true], ["IT", false]]);
  assert.equal(departmentStatus(checks[0]), "3 more questions needed; Medium short by 4; Hard short by 2");
  assert.equal(departmentStatus(checks[1]), "Ready");
  assert.equal(departmentStatus(checks[2]), "Medium short by 4; Hard short by 2");
});

test("employees without a department are reported as unable to start", () => {
  const checks = departmentChecks(summary([department("No department", 0, undefined, null)]), 10, null);
  assert.equal(checks[0].ready, false);
  assert.match(departmentStatus(checks[0]), /No department recorded/);
});

test("the training notice names only the short departments", () => {
  const text = describePool(summary([department("Sales", 7), department("HR", 20)]), "Shoonya");
  assert.match(text, /Sales: 7 of 10 questions\. Only Sales employees are held\./);
  assert.doesNotMatch(text, /HR/);
  assert.equal(describePool(summary([department("HR", 20)]), "Shoonya"), "Every department's question pool satisfies this assessment.");
});

test("the configuration rule explains department-only selection and the no-fallback rule", () => {
  assert.match(DEPARTMENT_WISE_RULE, /own department/);
  assert.match(DEPARTMENT_WISE_RULE, /without a department, are never used/);
  assert.match(DEPARTMENT_IMPORT_HELP, /no department is ever created/);
});

test("question preview rows show their department, or mark legacy questions", () => {
  assert.equal(rowDepartment({ status: "VALID", department: "Sales", legacy: false }), "Sales");
  assert.equal(rowDepartment({ status: "IMPORTED", department: null, legacy: true }), "No department (legacy)");
  assert.equal(rowDepartment({ status: "INVALID" }), "—");
});

test("the post-import recheck says who was scheduled and who still waits", () => {
  assert.equal(recheckSummary(null), "");
  assert.equal(recheckSummary({ scheduled: [], still_waiting: [] }), "");
  assert.equal(
    recheckSummary({ scheduled: [{ employee_code: "E1", employee_name: "A" }], still_waiting: [{ employee_code: "E2", employee_name: "B", reason: "IT short" }, { employee_code: "E3", employee_name: "C", reason: "IT short" }] }),
    "1 waiting employee now has a scheduled assessment. 2 employees still wait for questions in their department.",
  );
});
