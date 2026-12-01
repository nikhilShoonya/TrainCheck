import { expect, test, type BrowserContext, type Page } from "@playwright/test";

/* Induction detail page (30 Nov 2026): the heading actions, tabs, filters and Employees table at desktop, tablet and
   phone widths, and Remove on each employee row. All API traffic is mocked with synthetic data; run against an
   isolated frontend with BACKEND_URL on an unused port, or E2E_BASE_URL. */
const INDUCTION = "3f2a1b0c-9d8e-4f7a-8b6c-5d4e3f2a1b0c";
const BATCH = { id: "batch-1", label: "November 2026 · Batch 1 · Synthetic Resource", year: 2026, month: 11, batch_number: 1, name: "Synthetic Resource", start_date: null };

function newWorld() {
  const member = (i: number, name: string, status: string) => ({
    employee_id: `employee-${i}`, employee_code: `S${100 + i}`, full_name: name, department: "Synthetic Resource", employment_status: "ACTIVE", batch: BATCH,
    added_at: "2026-11-27T07:52:00Z", assignment_id: status === "NOT_ASSIGNED" ? null : `assignment-${i}`, status, status_label: status, assigned_at: null, assigned_batch: null, result_status: null,
  });
  return {
    members: [member(1, "Synthetic Alpha", "ASSIGNED"), member(2, "Synthetic Beta", "NOT_ASSIGNED"), member(3, "Synthetic Gamma", "IN_PROGRESS")],
    removals: [] as string[],
    batchLoads: 0,
    unknown: [] as string[],
    delayMs: 0,
  };
}

async function mockApi(context: BrowserContext, world: ReturnType<typeof newWorld>) {
  await context.addInitScript(() => { document.cookie = "tc_csrf=synthetic-test; path=/"; });
  await context.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace("/api/v1", "");
    const json = (data: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(status === 200 ? { data } : data) });
    if (path === "/auth/me") return json({ user: { id: "synthetic-admin", employee_id: "admin-employee", employee_code: "ADMIN", full_name: "Synthetic Admin", email: "admin@example.test", roles: ["LD_ADMIN", "EMPLOYEE"], primary_role: "LD_ADMIN", features: { behaviour: false } } });
    if (path === "/me/access-state") return json({ access_status: "DASHBOARD_ALLOWED", pending_count: 0, next_action: "OPEN_DASHBOARD", queue: [], unavailable: [], feedback_due: null, next_change_at: null, server_now: new Date().toISOString() });
    if (path === `/admin/inductions/${INDUCTION}`)
      return json({ id: INDUCTION, induction_code: "IND-SYN", name: "Synthetic Resource", category: null, description: null, trainer: null, status: "ACTIVE", counts: { assigned: 2, completed: 0, pending: 2, assessment_submitted: 0, batches: 1, members: world.members.length }, created_at: "2026-11-27T07:52:00Z" });
    if (path === `/admin/inductions/${INDUCTION}/batches`) {
      world.batchLoads += 1;
      return json([{ ...BATCH, members: world.members.length, assigned: 2, assessment_submitted: 0, feedback_submitted: 0, completed: 0, created_at: "2026-11-27T07:52:00Z" }]);
    }
    if (path === `/admin/inductions/${INDUCTION}/members`) return json(world.members);
    if (path === `/admin/inductions/${INDUCTION}/batches/${BATCH.id}/eligible`)
      // 85 synthetic employees of several departments, as in a real Assign Employees list.
      return json(Array.from({ length: 85 }, (_, i) => ({
        employee_id: `eligible-${i}`, employee_code: String(1000 + i), full_name: `Synthetic Person ${String(i + 1).padStart(2, "0")}`,
        department: ["Customer Support", "Sales", "Human Resource", "Finance"][i % 4], in_batch: false, eligible: true, state: "ELIGIBLE", reason: null, existing: null,
      })));
    const removal = path.match(new RegExp(`^/admin/inductions/${INDUCTION}/batches/${BATCH.id}/members/(.+)$`));
    if (removal && request.method() === "DELETE") {
      world.removals.push(removal[1]);
      if (world.delayMs) await new Promise((r) => setTimeout(r, world.delayMs));
      const found = world.members.find((m) => m.employee_id === removal[1]);
      if (!found) return json({ error: { code: "NOT_FOUND", message: "This employee is no longer in this batch." } }, 404);
      if (found.status === "IN_PROGRESS") return json({ error: { code: "ATTEMPT_IN_PROGRESS", message: `${found.full_name} is taking the induction assessment right now. Nothing was removed.` } }, 409);
      world.members = world.members.filter((m) => m !== found);
      return json({ removed: true, outcome: found.status === "ASSIGNED" ? "ASSIGNMENT_CANCELLED" : "MEMBERSHIP_REMOVED", batch: BATCH, employee: { id: found.employee_id, employee_code: found.employee_code, full_name: found.full_name } });
    }
    if (request.method() !== "GET") {
      world.unknown.push(`${request.method()} ${path}`);
      return json({ error: { code: "NOT_MOCKED", message: "Unexpected mutation." } }, 500);
    }
    return json([]);
  });
}

async function open(page: Page, width: number) {
  await page.setViewportSize({ width, height: 900 });
  await page.goto(`/lnd/induction/${INDUCTION}?tab=employees`);
  await expect(page.getByRole("heading", { level: 1, name: /Synthetic Resource/ })).toBeVisible();
  await expect(page.getByText("3 of 3 employees")).toBeVisible();
}

/** Boxes of the four heading actions, and whether any label is clipped. */
async function actionBoxes(page: Page) {
  return page.locator(".induction-actions > .btn").evaluateAll((buttons) =>
    buttons.map((b) => {
      const r = b.getBoundingClientRect();
      return { text: b.textContent?.trim() ?? "", x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height), clipped: b.scrollWidth > b.clientWidth + 1, primary: b.classList.contains("primary") };
    }),
  );
}

function overlaps(a: { x: number; y: number; w: number; h: number }, b: { x: number; y: number; w: number; h: number }) {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}

test.describe("Induction detail page (mocked API)", () => {
  let world: ReturnType<typeof newWorld>;
  test.beforeEach(async ({ context }) => {
    world = newWorld();
    await mockApi(context, world);
  });
  test.afterEach(() => {
    expect(world.unknown, "no unexpected mutation").toEqual([]);
  });

  for (const [width, layout] of [[1440, "row"], [1280, "row"], [1024, "grid2"], [768, "grid2"], [390, "grid2"], [360, "grid2"], [320, "grid1"]] as const) {
    test(`layout at ${width}px: actions ${layout}, no sideways page scroll`, async ({ page }) => {
      await open(page, width);
      const boxes = await actionBoxes(page);
      expect(boxes.map((b) => b.text)).toEqual(["Edit details", "Create Batch", "Add Employee", "Assign Employees"]);
      expect(boxes.filter((b) => b.clipped), "no clipped label").toEqual([]);
      expect(boxes.map((b) => b.primary)).toEqual([false, false, false, true]);
      expect(new Set(boxes.map((b) => b.h)).size, "equal heights").toBe(1);
      for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) expect(overlaps(boxes[i], boxes[j]), `${boxes[i].text} / ${boxes[j].text}`).toBe(false);

      const heading = await page.locator(".induction-heading > div").first().boundingBox();
      const rows = new Set(boxes.map((b) => b.y)).size;
      const columns = new Set(boxes.map((b) => b.x)).size;
      if (layout === "row") {
        expect(rows, "one row").toBe(1);
        expect(boxes[0].x, "beside the title").toBeGreaterThan(heading!.x + heading!.width - 1);
      } else {
        expect(boxes[0].y, "below the title").toBeGreaterThanOrEqual(heading!.y + heading!.height);
        expect([rows, columns]).toEqual(layout === "grid2" ? [2, 2] : [4, 1]);
        if (layout === "grid2") expect(Math.abs(boxes[0].w - boxes[1].w), "balanced columns").toBeLessThanOrEqual(1);
      }

      // The page never scrolls sideways; a wide table scrolls inside its own container only.
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow).toBeLessThanOrEqual(0);

      // The five tabs stay on one line above phone width and wrap into an even grid on phones, never clipped.
      // Filters: three columns on desktop, stacked on phones. Rows are counted with a few pixels' tolerance.
      const lines = (tops: number[]) => tops.sort((a, b) => a - b).filter((t, i, all) => i === 0 || t - all[i - 1] > 4).length;
      const tabBoxes = await page.locator(".induction-tabs:not(.induction-subtabs) > .btn").evaluateAll((t) => t.map((b) => ({ top: b.getBoundingClientRect().top, clipped: b.scrollWidth > b.clientWidth + 1 })));
      expect(tabBoxes).toHaveLength(5);
      expect(tabBoxes.filter((t) => t.clipped)).toEqual([]);
      const tabLines = lines(tabBoxes.map((t) => t.top));
      if (width > 640) expect(tabLines).toBe(1);
      else expect(tabLines).toBeLessThanOrEqual(width >= 360 ? 2 : 3);
      const filters = await page.locator(".induction-member-filters > .field").evaluateAll((f) => f.map((e) => e.getBoundingClientRect().top));
      expect(lines(filters)).toBe(width > 1000 ? 1 : width > 640 ? 2 : 3);

      await expect(page.getByRole("button", { name: "Remove Synthetic Alpha from November 2026 · Batch 1 · Synthetic Resource" })).toBeVisible();
      await page.screenshot({ path: `test-results/induction-detail-${width}.png`, fullPage: true });
    });
  }

  test("Remove confirms, sends one request, refreshes the list and counts", async ({ page }) => {
    await open(page, 1280);
    world.delayMs = 400;
    const batchLoads = world.batchLoads;
    await page.getByRole("button", { name: /^Remove Synthetic Alpha/ }).click();
    const dialog = page.getByRole("dialog", { name: "Remove employee from batch" });
    await expect(dialog).toContainText("Remove Synthetic Alpha (S101) from November 2026 · Batch 1 · Synthetic Resource?");
    await expect(dialog).toContainText("assignment is cancelled too");
    await expect(dialog).toContainText("employee account, sign-in and other records are not changed");
    await page.screenshot({ path: "test-results/induction-remove-dialog.png" });

    const confirm = dialog.getByRole("button", { name: "Remove from batch" });
    await confirm.click();
    await expect(dialog.getByRole("button", { name: "Removing…" })).toBeDisabled();
    await dialog.getByRole("button", { name: "Removing…" }).click({ force: true }); // A second press sends nothing.
    await expect(dialog).toBeHidden();
    expect(world.removals).toEqual(["employee-1"]);
    await expect(page.locator("#toast")).toContainText("Synthetic Alpha removed from November 2026 · Batch 1 · Synthetic Resource.");
    await expect(page.getByText("2 of 2 employees")).toBeVisible();
    await expect(page.getByRole("button", { name: /^Remove Synthetic Alpha/ })).toHaveCount(0);
    await expect.poll(() => world.batchLoads).toBeGreaterThan(batchLoads);
  });

  for (const width of [1280, 390]) {
    test(`Assign Employees shows five rows and scrolls the rest inside the box at ${width}px`, async ({ page }) => {
      await open(page, width);
      await page.getByRole("button", { name: "Assign Employees" }).click();
      const dialog = page.getByRole("dialog", { name: "Assign employees" });
      const list = dialog.getByRole("group", { name: "Employees to assign" });
      await expect(list.locator("label")).toHaveCount(85);
      const box = await list.evaluate((el) => {
        const top = el.getBoundingClientRect().top;
        const bottom = el.getBoundingClientRect().bottom;
        const rows = new Set([...el.querySelectorAll("label")].filter((l) => l.getBoundingClientRect().bottom <= bottom + 1).map((l) => Math.round(l.getBoundingClientRect().top - top)));
        return { scrolls: el.scrollHeight > el.clientHeight + 1, overflow: getComputedStyle(el).overflowY, fullRows: rows.size };
      });
      expect(box).toEqual({ scrolls: true, overflow: "auto", fullRows: 5 });
      // The last employee is reached by scrolling inside the box, and can be chosen.
      const last = list.getByText("Synthetic Person 85");
      await last.scrollIntoViewIfNeeded();
      await list.locator("label").last().locator("input").check();
      await expect(dialog.getByText("1 selected")).toBeVisible();
      await page.screenshot({ path: `test-results/induction-assign-list-${width}.png` });
    });
  }

  test("a refused removal shows the reason and keeps the row", async ({ page }) => {
    await open(page, 390);
    await page.getByRole("button", { name: /^Remove Synthetic Gamma/ }).click();
    const dialog = page.getByRole("dialog", { name: "Remove employee from batch" });
    await expect(dialog).toContainText("taking the induction assessment right now");
    await dialog.getByRole("button", { name: "Remove from batch" }).click();
    await expect(dialog.getByRole("alert")).toContainText("Synthetic Gamma is taking the induction assessment right now. Nothing was removed.");
    await expect(dialog.getByRole("button", { name: "Remove from batch" })).toBeEnabled();
    await page.screenshot({ path: "test-results/induction-remove-refused-390.png" });
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(page.getByText("3 of 3 employees")).toBeVisible();
  });
});
