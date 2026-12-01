/* Several inductions per employee (1 Dec 2026): each induction's result page, what comes next, and the wording shown
   when more than one induction is waiting. The server decides the order; these helpers only present it.
   Run: npm run test:unit */
import assert from "node:assert/strict";
import { test } from "node:test";
import { landingPath } from "@/components/shell/nav";
import { assessmentLabel, inductionResultHref, joinNames, pendingNote, remainingInductions } from "@/features/induction/inductionView";

const item = (assignment_id, name, status) => ({ assignment_id, status, induction: { id: `i-${assignment_id}`, name, description: null } });

test("each induction has its own result page; without an ID it is the one owed now", () => {
  assert.equal(inductionResultHref("a1"), "/induction/result?assignment=a1");
  assert.equal(inductionResultHref("a b"), "/induction/result?assignment=a%20b");
  assert.equal(inductionResultHref(null), "/induction/result");
  assert.equal(inductionResultHref(undefined), "/induction/result");
});

test("the remaining inductions keep the server's order and skip the current and completed ones", () => {
  const list = [item("it", "IT Induction", "FEEDBACK_PENDING"), item("hr", "HR Induction", "ASSIGNED"), item("fin", "Finance Policies", "ASSIGNED"), item("old", "Old Induction", "COMPLETED")];
  assert.deepEqual(remainingInductions(list, "it"), ["HR Induction", "Finance Policies"]);
  assert.deepEqual(remainingInductions(list, "hr"), ["IT Induction", "Finance Policies"]);
  assert.deepEqual(remainingInductions([item("it", "IT Induction", "ASSIGNED")], "it"), []);
});

test("names read as a sentence", () => {
  assert.equal(joinNames([]), "");
  assert.equal(joinNames(["IT Induction"]), "IT Induction");
  assert.equal(joinNames(["IT Induction", "HR Induction"]), "IT Induction and HR Induction");
  assert.equal(joinNames(["A", "B", "C"]), "A, B and C");
});

test("a note appears only when more than one induction is waiting", () => {
  assert.equal(pendingNote(1, "IT Induction", []), null);
  assert.equal(pendingNote(0, "IT Induction", ["HR Induction"]), null);
  assert.equal(pendingNote(2, "IT Induction", []), null);
  assert.equal(
    pendingNote(2, "IT Induction", ["HR Induction"]),
    "You have 2 inductions to complete. IT Induction comes first, then HR Induction. Each has its own assessment and feedback form.",
  );
});

test("each induction's assessment state comes from its own attempt", () => {
  assert.equal(assessmentLabel(null), "Not started");
  assert.equal(assessmentLabel({ id: "x", status: "IN_PROGRESS", result_status: null, submitted_at: null }), "In progress");
  assert.equal(assessmentLabel({ id: "x", status: "SUBMITTED", result_status: "PASSED", submitted_at: "2026-12-01T09:00:00Z" }), "Passed");
  assert.equal(assessmentLabel({ id: "x", status: "TIMED_OUT", result_status: "NOT_PASSED", submitted_at: "2026-12-01T09:00:00Z" }), "Not passed");
});

test("after one induction's feedback the gate decision leads to the next induction, then the workspace", () => {
  const employee = { primary_role: "EMPLOYEE", roles: ["EMPLOYEE"] };
  assert.equal(landingPath(employee, { access_status: "INDUCTION_REQUIRED" }), "/induction");
  assert.equal(landingPath(employee, { access_status: "INDUCTION_FEEDBACK_REQUIRED" }), "/induction/result");
});
