/* Induction-specific configuration (30 Nov 2026): the selected induction's tabs, its Manage Questions link and Back,
   and the Induction Feedback Form's acknowledgement and e-signature rules. Run: npm run test:unit */
import assert from "node:assert/strict";
import { test } from "node:test";
import { backTarget } from "@/components/shell/backNav";
import { asDetailTab, cleanName, DETAIL_TABS, inductionDetailHref, inductionHref, inductionQuestionsHref, isTypedName, missingStep, previewQuestions } from "@/features/induction/inductionView";

const ID = "3f2b8c1e-9a4d-4e6f-8b1a-2c3d4e5f6a7b";
const admin = (pathname, query = "") => backTarget({ pathname, params: new URLSearchParams(query), previous: null, role: "LD_ADMIN", roles: ["LD_ADMIN", "EMPLOYEE"] });

test("a selected induction has its own Assessment and Feedback Form tabs", () => {
  assert.deepEqual(DETAIL_TABS.map(([, label]) => label), ["Batches", "Employees", "Assessment", "Feedback Form", "Records"]);
  assert.equal(asDetailTab("assessment"), "assessment");
  assert.equal(asDetailTab("feedback"), "feedback");
  assert.equal(asDetailTab("something-else"), "batches");
  assert.equal(inductionDetailHref(ID, "feedback"), `/lnd/induction/${ID}?tab=feedback`);
  // The main page has no common configuration tabs any more; only the card search is kept.
  assert.equal(inductionHref(), "/lnd/induction");
  assert.equal(inductionHref(" it "), "/lnd/induction?q=it");
});

test("Manage Questions belongs to one induction and Back returns to its Assessment tab", () => {
  assert.equal(inductionQuestionsHref(ID), `/lnd/induction/${ID}/questions`);
  assert.deepEqual(admin(`/lnd/induction/${ID}/questions`), { label: "Back to Assessment", href: `/lnd/induction/${ID}?tab=assessment` });
  assert.deepEqual(admin(`/lnd/induction/${ID}`, "cards=hr"), { label: "Back to Induction", href: "/lnd/induction?q=hr" });
});

test("the e-signature is a typed full name", () => {
  for (const name of ["Aarav Sharma", "Anne-Marie O'Neil", "J. R. Rao", "José Núñez", "अरव शर्मा", "  Aarav   Sharma "]) assert.equal(isTypedName(name), true, name);
  for (const name of ["", "   ", "A", "A1", "<b>", "=HYPERLINK()", "Aarav--Sharma", "Sharma-", "x".repeat(121)]) assert.equal(isTypedName(name), false, name);
  assert.equal(cleanName("  Aarav   Sharma "), "Aarav Sharma");
});

test("submission waits for every rating, the acknowledgement and the signature, in that order", () => {
  const ready = { questions: 3, rated: 3, acknowledged: true, signing: true, name: "Aarav Sharma" };
  assert.equal(missingStep(ready), null);
  assert.equal(missingStep({ ...ready, rated: 2 }), "Please rate all 3 questions.");
  assert.equal(missingStep({ ...ready, rated: 2, acknowledged: false }), "Please rate all 3 questions.");
  assert.equal(missingStep({ ...ready, acknowledged: false }), "Confirm that this feedback reflects your induction experience.");
  assert.match(missingStep({ ...ready, signing: false }), /^Select E-sign/);
  assert.match(missingStep({ ...ready, name: "  " }), /^Select E-sign/);
  assert.match(missingStep({ ...ready, name: "A1" }), /letters only/);
});

test("L&D's preview uses the same rating controls as the employee's form", () => {
  const [scale, stars] = previewQuestions([
    { key: "q1", section: "Induction Experience", text: "How clearly were the HR policies explained?", control: "SCALE" },
    { key: "q2", section: "Induction Experience", text: "Rate the laptop handover", control: "STARS" },
  ]);
  assert.deepEqual(scale.options.map((o) => o.label), ["Very Poor", "Poor", "Neutral", "Good", "Excellent"]);
  assert.equal(scale.stars, false);
  assert.deepEqual([stars.stars, stars.low_label, stars.high_label], [true, "1 star", "5 stars"]);
});
