import { expect, test, type BrowserContext, type Page } from "@playwright/test";

/* Induction-specific configuration and the Induction Feedback Form (30 Nov 2026): the employee's form (acknowledgement
   and typed-name e-signature, matching the reference layout) and a selected induction's own Assessment and Feedback
   Form tabs. All API traffic is mocked with synthetic data; run against an isolated frontend with BACKEND_URL on an
   unused port, or E2E_BASE_URL. */
const INDUCTION = "4b3c2d1e-0f9a-4b8c-9d7e-6f5a4b3c2d1e";
const ATTEMPT = "5c4d3e2f-1a0b-4c9d-8e7f-6a5b4c3d2e1f";
const SCALE = ["Very Poor", "Poor", "Neutral", "Good", "Excellent"].map((label, i) => ({ value: i + 1, label }));
const QUESTIONS = ["How clearly were the HR policies explained?", "How useful was the leave and attendance guidance?", "How helpful was your overall HR induction?"].map((text, i) => ({
  key: `q${i + 1}`, text, section: "Induction Experience", short_label: text.slice(0, 20), options: SCALE, stars: false, low_label: "Very Poor", high_label: "Excellent",
}));

function newWorld() {
  return { posted: [] as Record<string, unknown>[], configured: true };
}

async function mockApi(context: BrowserContext, world: ReturnType<typeof newWorld>, role: "EMPLOYEE" | "LD_ADMIN") {
  await context.addInitScript(() => { document.cookie = "tc_csrf=synthetic-test; path=/"; });
  await context.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace("/api/v1", "");
    const json = (data: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(status === 200 ? { data } : data) });
    const submitted = world.posted.length > 0;
    if (path === "/auth/me")
      return json({ user: { id: "synthetic-user", employee_id: "employee-1", employee_code: "S001", full_name: "Synthetic Learner", email: "learner@example.test", roles: role === "LD_ADMIN" ? ["LD_ADMIN", "EMPLOYEE"] : ["EMPLOYEE"], primary_role: role, features: { behaviour: false } } });
    if (path === "/me/access-state")
      return json({ access_status: role === "EMPLOYEE" && !submitted ? "INDUCTION_FEEDBACK_REQUIRED" : "DASHBOARD_ALLOWED", pending_count: 0, next_action: "OPEN_DASHBOARD", queue: [], unavailable: [], feedback_due: null, next_change_at: null, server_now: new Date().toISOString() });
    if (path === "/me/induction")
      return json({ assigned: true, pending: submitted ? 0 : 1, inductions: [], assignment_id: "assignment-1", status: submitted ? "COMPLETED" : "FEEDBACK_PENDING", induction: { id: INDUCTION, name: "HR Induction", description: null }, assessment_title: "HR Induction Assessment", batch_label: "November 2026 · Batch 1", ready: true, requirement: submitted ? null : "FEEDBACK", facts: null, attempt: { id: ATTEMPT, status: "SUBMITTED", result_status: "PASSED", submitted_at: "2026-11-30T09:00:00Z", expires_at: "2026-11-30T09:15:00Z" }, active_attempt_id: null });
    if (path === `/me/induction/attempts/${ATTEMPT}/result`)
      return json({ attempt_id: ATTEMPT, attempt_status: "SUBMITTED", score_percent: 80, result_status: "PASSED", pass_mark_percent: 60, obtained_marks: 4, total_marks: 5, started_at: "2026-11-30T08:50:00Z", submitted_at: "2026-11-30T09:00:00Z", submission_reason: "MANUAL", time_taken_seconds: 600, question_count: 5, answered_count: 5, correct_count: 4, settings_version: 1, topics: [], violations: [], assessment_type: "INDUCTION", training_title: "HR Induction Assessment", induction_name: "HR Induction", batch_label: "November 2026 · Batch 1", attempt_number: 1, max_attempts: 1, explanations_enabled: false, induction_status: "FEEDBACK_PENDING", feedback_submitted: false, feedback_submitted_at: null, completed_at: null });
    if (path === "/me/induction/feedback" && request.method() === "POST") {
      world.posted.push(request.postDataJSON());
      const body = request.postDataJSON();
      return json({ assignment_id: "assignment-1", required: false, submitted: true, submitted_at: "2026-11-30T09:05:00Z", training_title: "HR Induction", induction_name: "HR Induction", description: "", acknowledgement: "", signature_name: body.signature_name, signed_at: "2026-11-30T09:05:00Z", form_version: 1, questions: QUESTIONS, comment_enabled: true, comment_label: null });
    }
    if (path === "/me/induction/feedback")
      return json({ assignment_id: "assignment-1", required: true, submitted: false, submitted_at: null, training_title: "HR Induction", induction_name: "HR Induction", description: "When you submit this form, it will not automatically collect your details like name and email address unless you provide it yourself.", acknowledgement: "I confirm that this feedback reflects my induction experience.", signature_name: null, signed_at: null, form_version: 1, questions: QUESTIONS, comment_enabled: true, comment_label: null });
    if (path === `/admin/inductions/${INDUCTION}`)
      return json({ id: INDUCTION, induction_code: "IND-HR", name: "HR Induction", category: null, description: null, trainer: null, status: "ACTIVE", counts: { assigned: 0, completed: 0, pending: 0, assessment_submitted: 0, batches: 1, members: 0 }, configuration_ready: world.configured, created_at: "2026-11-27T07:52:00Z" });
    if (path === `/admin/inductions/${INDUCTION}/configuration`) {
      const ready = world.configured;
      return json({
        induction: { id: INDUCTION, name: "HR Induction", status: "ACTIVE" },
        readiness: { ready, assessment: { ready, problems: ready ? [] : ["Set the assessment rules: duration, pass mark and violation limit."], question_count: ready ? 5 : 0, total_marks: ready ? 5 : 0 }, feedback: { ready, problems: ready ? [] : ["Create this induction's feedback form (at least one question)."], question_count: ready ? 3 : 0 } },
        settings: ready ? { id: "settings-1", version: 2, duration_seconds: 900, pass_mark_percent: 60, violation_limit: 3, require_fullscreen: true, max_attempts: 1, created_at: null } : null,
        feedback_form: ready ? { id: "form-1", version: 1, questions: QUESTIONS.map((q) => ({ key: q.key, section: q.section, text: q.text, control: "SCALE" })), comment_enabled: true, comment_label: null, created_at: null } : null,
      });
    }
    if (request.method() !== "GET") return json({ error: { code: "NOT_MOCKED", message: "Unexpected mutation." } }, 500);
    return json([]);
  });
}

const overflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test.describe("Induction Feedback Form (mocked API)", () => {
  let world: ReturnType<typeof newWorld>;

  for (const width of [1280, 390]) {
    test(`employee signs and submits the form at ${width}px`, async ({ context, page }) => {
      world = newWorld();
      await mockApi(context, world, "EMPLOYEE");
      await page.setViewportSize({ width, height: 900 });
      await page.goto("/induction/result");
      const dialog = page.getByRole("dialog", { name: "Induction Feedback Form" });
      await expect(dialog).toBeVisible();
      await expect(dialog.getByText("When you submit this form, it will not automatically collect your details")).toBeVisible();
      await expect(dialog.locator(".induction-feedback-meta")).toContainText("Required *");
      await expect(dialog.getByText("HR Induction", { exact: true })).toBeVisible();
      await expect(dialog.getByRole("heading", { name: "1. Induction Experience" })).toBeVisible();
      await expect(dialog.getByRole("heading", { name: "User Acknowledgement" })).toBeVisible();
      await expect(dialog.getByText("0 of 3 rated")).toBeVisible();
      await expect(dialog.getByLabel("Full name")).toHaveCount(0); // Revealed by E-sign only.

      // Nothing is sent until every step is done; each message names the next step.
      const submit = dialog.getByRole("button", { name: "Submit", exact: true });
      await submit.click();
      await expect(dialog.getByText("Please rate all 3 questions.")).toBeVisible();
      for (const [i, q] of QUESTIONS.entries()) await dialog.getByRole("radiogroup", { name: q.text }).getByLabel(i === 1 ? "Excellent" : "Good").check({ force: true });
      await expect(dialog.getByText("3 of 3 rated")).toBeVisible();
      await submit.click();
      await expect(dialog.getByText("Confirm that this feedback reflects your induction experience.")).toBeVisible();
      await dialog.getByRole("checkbox", { name: /I confirm that this feedback reflects my induction experience/ }).check();
      await submit.click();
      await expect(dialog.getByText("Select E-sign and type your full name to sign the form.")).toBeVisible();
      const name = dialog.getByLabel("Full name");
      await expect(name).toBeFocused(); // Submit opened the signature step.
      await name.fill("A1");
      await submit.click();
      await expect(dialog.getByText(/letters only/)).toBeVisible();
      await name.fill("  Aarav   Sharma ");
      await expect(dialog.locator(".induction-signature")).toHaveText("Aarav Sharma");
      await expect(dialog.getByText("Your typed full name will appear as your e-signature.")).toBeVisible();
      await dialog.getByLabel("Additional comments or suggestions (optional)").fill("Clear and friendly.");
      expect(world.posted).toEqual([]);

      // Layout: E-sign and Submit sit side by side; nothing spills out of the dialog or the page.
      const [esign, send] = await Promise.all([dialog.getByRole("button", { name: "E-sign" }).boundingBox(), submit.boundingBox()]);
      expect(Math.abs((esign?.y ?? 0) - (send?.y ?? 1))).toBeLessThan(2);
      expect((esign?.x ?? 0) < (send?.x ?? 0)).toBe(true);
      expect(await dialog.evaluate((d) => d.scrollWidth - d.clientWidth)).toBeLessThanOrEqual(0);
      expect(await overflow(page)).toBeLessThanOrEqual(0);
      await page.screenshot({ path: `test-results/induction-feedback-form-${width}.png`, fullPage: false });

      await submit.click();
      await expect(dialog).toBeHidden();
      expect(world.posted).toEqual([{ assignment_id: "assignment-1", ratings: { q1: 4, q2: 5, q3: 4 }, comment: "Clear and friendly.", acknowledged: true, signature_name: "Aarav Sharma" }]);
      await expect(page.getByText("Thank you for your feedback.")).toBeVisible();
    });
  }

  test("a selected induction configures its own assessment and feedback form", async ({ context, page }) => {
    world = newWorld();
    await mockApi(context, world, "LD_ADMIN");
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto(`/lnd/induction/${INDUCTION}?tab=assessment`);
    await expect(page.getByRole("tab", { name: "Assessment" })).toHaveAttribute("aria-selected", "true");
    await expect(page.getByText("HR Induction Assessment")).toBeVisible();
    await expect(page.getByRole("link", { name: "Manage Questions" })).toHaveAttribute("href", `/lnd/induction/${INDUCTION}/questions`);
    await expect(page.getByText("Changes here do not affect other inductions.")).toBeVisible();

    await page.getByRole("tab", { name: "Feedback Form" }).click();
    await expect(page.getByRole("heading", { name: "HR Induction Feedback Form" })).toBeVisible();
    await page.getByRole("button", { name: "Preview" }).click();
    const preview = page.getByRole("dialog", { name: "Induction Feedback Form (preview)" });
    await expect(preview.getByRole("heading", { name: "User Acknowledgement" })).toBeVisible();
    await preview.getByRole("button", { name: "E-sign" }).click();
    await expect(preview.getByLabel("Full name")).toBeVisible();
    await page.screenshot({ path: "test-results/induction-feedback-preview-1280.png" });
  });

  test("an unconfigured induction says what is missing, and phone tabs fit", async ({ context, page }) => {
    world = newWorld();
    world.configured = false;
    await mockApi(context, world, "LD_ADMIN");
    await page.setViewportSize({ width: 390, height: 900 });
    await page.goto(`/lnd/induction/${INDUCTION}`);
    await expect(page.getByText("This induction is not ready yet.")).toBeVisible();
    await page.getByRole("button", { name: "Feedback Form", exact: true }).click();
    await expect(page.getByText("HR Induction has no feedback form yet.")).toBeVisible();
    const tabs = await page.locator(".induction-tabs:not(.induction-subtabs) [role=tab]").evaluateAll((all) => all.map((t) => ({ clipped: t.scrollWidth > t.clientWidth + 1, right: t.getBoundingClientRect().right })));
    expect(tabs).toHaveLength(5);
    expect(tabs.filter((t) => t.clipped)).toEqual([]);
    expect(await overflow(page)).toBeLessThanOrEqual(0);
    await page.screenshot({ path: "test-results/induction-unconfigured-390.png", fullPage: true });
  });
});
