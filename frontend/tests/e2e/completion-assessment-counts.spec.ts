import { expect, test, type BrowserContext, type Page } from "@playwright/test";

/* Training Completion (30 Nov 2026): "Assessment submitted X/Y" on the training cards, and the employee page's five
   summary counts (assessment submitted and failed added), at desktop, tablet and phone widths. All API traffic is
   mocked with synthetic data; run against an isolated frontend with BACKEND_URL on an unused port, or E2E_BASE_URL. */
const TRAINING = "7a1c2e3d-4b5f-4a6b-8c7d-9e0f1a2b3c4d";
const OTHER = "8b2d3f4e-5c6a-4b7c-9d8e-0f1a2b3c4d5e";

const training = (id: string, title: string, assigned: number, completed: number, submitted: number, failed: number) => ({
  id, title, training_code: id.slice(0, 6), status: "ACTIVE", description: "Synthetic training used to check the layout of the completion cards.",
  assigned_count: assigned, completed_count: completed, assessment_submitted_count: submitted, assessment_failed_count: failed, pending_scheduling_count: 0, unavailable_count: 0,
});

function row(i: number, latest: "PASSED" | "NOT_PASSED" | null, state: string) {
  return {
    id: `enrolment-${i}`, employee_id: `employee-${i}`, employee_name: `Synthetic ${String(i).padStart(2, "0")}`, employee_code: `E${String(i).padStart(3, "0")}`,
    department: "Synthetic", training_id: TRAINING, training_title: "Synthetic awareness", batch_name: null, assigned_at: "2026-11-20T07:52:00Z", attendance_status: "PRESENT",
    completed_at: "2026-11-23T00:00:00Z", completion_source: "MANUAL", due_at: "2026-11-23T00:00:00Z", assessment_state: state, assessment_issue: null,
    outcome: latest, latest_result: latest, retraining_flag: "NOT_REQUIRED", obligation_id: `obligation-${i}`, attempts_used: latest ? 1 : 0, attempts_completed: latest ? 1 : 0,
    max_attempts: 3, training_cycle: 1, retrainings: 0, retry_action: latest === "NOT_PASSED" ? "REATTEMPT" : null, refresher_acknowledged_at: null,
  };
}

// 6 assigned: one passed after an earlier fail (latest PASSED), one passed, one failed, one due, one waived, one in progress.
const ROWS = [row(1, "PASSED", "Submitted"), row(2, "PASSED", "Submitted"), row(3, "NOT_PASSED", "Awaiting approval"), row(4, null, "Due"), row(5, null, "Waived"), row(6, null, "In progress")];

async function mockApi(context: BrowserContext) {
  await context.addInitScript(() => { document.cookie = "tc_csrf=synthetic-test; path=/"; });
  await context.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace("/api/v1", "");
    const json = (data: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(status === 200 ? { data } : data) });
    if (path === "/auth/me") return json({ user: { id: "synthetic-admin", employee_id: "admin-employee", employee_code: "ADMIN", full_name: "Synthetic Admin", email: "admin@example.test", roles: ["LD_ADMIN", "EMPLOYEE"], primary_role: "LD_ADMIN", features: { behaviour: false } } });
    if (path === "/me/access-state") return json({ access_status: "DASHBOARD_ALLOWED", pending_count: 0, next_action: "OPEN_DASHBOARD", queue: [], unavailable: [], feedback_due: null, next_change_at: null, server_now: new Date().toISOString() });
    if (path === "/admin/trainings") return json([training(TRAINING, "Synthetic awareness", 6, 6, 3, 1), training(OTHER, "Synthetic product training for sales and client support", 0, 0, 0, 0)]);
    if (path === "/admin/enrolments") return json(ROWS);
    if (request.method() !== "GET") return json({ error: { code: "NOT_MOCKED", message: "Unexpected mutation." } }, 500);
    return json([]);
  });
}

const overflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test.describe("Training Completion assessment counts (mocked API)", () => {
  test.beforeEach(async ({ context }) => mockApi(context));

  for (const width of [1440, 1024, 768, 390, 320]) {
    test(`cards at ${width}px: submitted X/Y, same width, about one line taller`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.goto("/lnd/completion");
      const cards = page.locator(".completion-card");
      await expect(cards).toHaveCount(2);
      const first = cards.first();
      await expect(first.locator(".training-card-assessment")).toHaveText(/Assessment submitted\s*3\/6/);
      await expect(cards.nth(1).locator(".training-card-assessment")).toHaveText(/Assessment submitted\s*0\/0/);
      await expect(first.locator(".completion-counts")).toContainText("Assigned");
      await expect(first.locator("progress")).toHaveAttribute("value", "6");

      // Width: unchanged by this content (the grid decides it). Height: compare with the card without the new line.
      const measured = await first.evaluate((card) => {
        const before = card.getBoundingClientRect();
        const line = card.querySelector(".training-card-assessment") as HTMLElement;
        line.style.display = "none";
        const note = card.querySelector(".completion-note") as HTMLElement;
        note.style.margin = "12px 0 16px"; // The note's earlier spacing.
        const without = card.getBoundingClientRect();
        line.style.display = "";
        note.style.margin = "";
        return { width: before.width, widthWithout: without.width, grow: before.height - without.height };
      });
      expect(measured.width).toBe(measured.widthWithout);
      expect(measured.grow, "minimal height increase").toBeLessThanOrEqual(40);
      expect(await overflow(page)).toBeLessThanOrEqual(0);
      await page.screenshot({ path: `test-results/completion-cards-${width}.png`, fullPage: true });
    });

    test(`employee page at ${width}px: five summary counts, independent of search`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.goto(`/lnd/completion/${TRAINING}`);
      const summary = page.getByLabel("Training summary");
      await expect(summary).toBeVisible();
      const values = async () => summary.locator(".value").allInnerTexts();
      await expect.poll(values).toEqual(["6", "6", "0", "3/6", "1"]);
      await expect(summary.locator("dt")).toHaveText(["Assigned employees", "Completion recorded", "Completion awaiting", "Assessment submitted", "Assessment failed"]);
      await expect(summary.locator(".failed")).toHaveClass(/has-failed/);

      // Tiles neither overlap nor clip.
      const boxes = await summary.locator(":scope > div").evaluateAll((tiles) => tiles.map((t) => { const r = t.getBoundingClientRect(); return { x: r.left, y: r.top, w: r.width, h: r.height, clipped: t.scrollWidth > t.clientWidth + 1 }; }));
      expect(boxes.filter((b) => b.clipped)).toEqual([]);
      for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
        const [a, b] = [boxes[i], boxes[j]];
        expect(a.x < b.x + b.w - 1 && b.x < a.x + a.w - 1 && a.y < b.y + b.h - 1 && b.y < a.y + a.h - 1, `tiles ${i} and ${j} overlap`).toBe(false);
      }
      const rows = new Set(boxes.map((b) => Math.round(b.y))).size;
      expect(rows).toBe(width >= 1200 ? 1 : width > 640 ? 2 : width >= 360 ? 3 : 5);
      // Nothing reaches past the right edge except inside the table's own scroll container (and nothing absolutely
      // positioned escapes that container, such as a visually hidden button label).
      const wide = await page.evaluate(() =>
        [...document.querySelectorAll("body *")]
          .filter((e) => e.getBoundingClientRect().right > document.documentElement.clientWidth + 1 && (!e.closest(".table-wrap") || (getComputedStyle(e).position === "absolute" && !(e as HTMLElement).offsetParent?.closest(".table-wrap"))))
          .slice(0, 6)
          .map((e) => `${e.tagName.toLowerCase()}.${String(e.className).split(" ").join(".")} ${Math.round(e.getBoundingClientRect().right)}`),
      );
      expect(wide, "elements past the right edge").toEqual([]);
      expect(await overflow(page)).toBeLessThanOrEqual(0);
      await page.screenshot({ path: `test-results/completion-employees-${width}.png`, fullPage: true });

      // The search narrows the table only.
      await page.getByRole("searchbox", { name: "Search employees" }).fill("E003");
      await expect(page.getByText("1 of 6 employees match.")).toBeVisible();
      await expect.poll(values).toEqual(["6", "6", "0", "3/6", "1"]);
    });
  }
});
