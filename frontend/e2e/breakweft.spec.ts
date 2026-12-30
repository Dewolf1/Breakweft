import { test, expect } from "@playwright/test";
import path from "node:path";
import fs from "node:fs";

const CAPTURE = process.env.CAPTURE_SCREENSHOTS === "1";
const SHOT_DIR = path.resolve(process.cwd(), "../docs/screenshots");

async function saveShot(page: import("@playwright/test").Page, filename: string) {
  if (!CAPTURE) return;
  fs.mkdirSync(SHOT_DIR, { recursive: true });
  await page.waitForTimeout(350);
  await page.screenshot({ path: path.join(SHOT_DIR, filename), fullPage: true });
}

test.describe("Breakweft end-to-end resilience lab", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("validates bounds server-side, cancels cleanly, runs replay comparison, exports, and inspects history", async ({
    page,
  }) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "Breakweft" })).toBeVisible();
    await expect(page.getByText("sandbox healthy")).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText("payment-timeout-spike")).toBeVisible();

    // 1. Server-side validation rejects invalid fault window (end < start)
    await page.getByRole("button", { name: "New" }).click();
    await page.getByLabel("Scenario Name").fill("e2e-invalid-window");
    await page.getByLabel("Start (s)").fill("6");
    await page.getByLabel("End (s)").fill("2");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText(/end_offset_s/i)).toBeVisible({ timeout: 5_000 });

    // 2. Create deterministic scenario for cancel/reset verification
    await page.getByLabel("Scenario Name").fill("e2e-cancel-check");
    await page.getByLabel("Description").fill("Deterministic cancellation and fault reset check.");
    await page.getByLabel("Deterministic Seed").fill("101");
    await page.getByLabel("Duration (s, 1–120)").fill("8");
    await page.getByLabel("Rate (RPS, 1–50)").fill("4");
    await page.getByLabel("Start (s)").fill("1");
    await page.getByLabel("End (s)").fill("6");
    await page.getByLabel("Delay (ms, 0–5000)").fill("800");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText(/Saved scenario "e2e-cancel-check"/)).toBeVisible();

    await page.getByRole("button", { name: "Run Naive Baseline" }).click();
    await expect(page.getByRole("heading", { name: "Live Experiment Telemetry" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Stop Run" })).toBeVisible();
    await expect(page.getByText(/SSE live|poll fallback/)).toBeVisible({ timeout: 5_000 });

    // Wait for at least one observed event to arrive live before cancelling
    await expect(page.locator("tbody tr").first()).toBeVisible({ timeout: 8_000 });
    await page.waitForTimeout(1_000);
    await page.getByRole("button", { name: "Stop Run" }).click();
    await expect(page.getByText("cancelled", { exact: true })).toBeVisible({ timeout: 10_000 });
    await expect(page.getByText("reset confirmed")).toBeVisible({ timeout: 10_000 });

    // 3. Create paired deterministic delay scenario & capture Scenario Editor
    await page.getByRole("button", { name: "Scenarios" }).click();
    await page.getByRole("button", { name: "New" }).click();
    await page.getByLabel("Scenario Name").fill("demo-payment-delay");
    await page
      .getByLabel("Description")
      .fill("900ms payment latency spike (80% primary, 0% retry) comparing naive vs resilient.");
    await page.getByLabel("Deterministic Seed").fill("42");
    await page.getByLabel("Duration (s, 1–120)").fill("6");
    await page.getByLabel("Rate (RPS, 1–50)").fill("5");
    await page.getByLabel("Concurrency (1–32)").fill("6");
    await page.getByLabel("Start (s)").fill("1");
    await page.getByLabel("End (s)").fill("4");
    await page.getByLabel("Delay (ms, 0–5000)").fill("900");
    await page.getByLabel("Retry Fault % (0–100)").fill("0");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText(/Saved scenario "demo-payment-delay"/)).toBeVisible();
    await saveShot(page, "scenario-editor.png");

    // 4. Run naive baseline to completion
    await page.getByRole("button", { name: "Run Naive Baseline" }).click();
    await expect(page.getByRole("button", { name: "Stop Run" })).toBeVisible();
    await expect(page.getByText("completed", { exact: true })).toBeVisible({ timeout: 25_000 });
    await expect(page.getByText("reset confirmed")).toBeVisible({ timeout: 10_000 });

    // 5. Verify run export download (JSON & Markdown)
    const runJsonPromise = page.waitForEvent("download");
    await page.getByRole("link", { name: "JSON" }).click();
    const runJsonDownload = await runJsonPromise;
    expect(runJsonDownload.suggestedFilename()).toMatch(/^breakweft-run-.*\.json$/);

    // 6. Replay resilient candidate to completion & capture Live Metrics
    await page.getByRole("button", { name: "Replay Resilient" }).click();
    await expect(page.getByRole("button", { name: "Stop Run" })).toBeVisible();
    await expect(page.getByText("completed", { exact: true })).toBeVisible({ timeout: 25_000 });
    await expect(page.getByText("reset confirmed")).toBeVisible({ timeout: 10_000 });
    await expect(page.getByText("mode: resilient")).toBeVisible();
    await expect(page.locator("tbody tr")).toHaveCount(30, { timeout: 10_000 });
    await saveShot(page, "live-metrics.png");

    // 7. Compare baseline vs candidate, verify exact plan_hash match & export
    await page.getByRole("button", { name: "Compare" }).click();
    await expect(page.getByText("Exact plan_hash match verified")).toBeVisible({ timeout: 10_000 });
    await expect(page.getByText("Caveats & Tradeoffs")).toBeVisible();
    await expect(page.getByText("Latency Quantiles Comparison")).toBeVisible();
    await saveShot(page, "comparison-view.png");

    const cmpMdPromise = page.waitForEvent("download");
    await page.getByRole("link", { name: "Markdown" }).click();
    const cmpMdDownload = await cmpMdPromise;
    expect(cmpMdDownload.suggestedFilename()).toMatch(/^breakweft-compare-.*\.md$/);

    const cmpJsonPromise = page.waitForEvent("download");
    await page.getByRole("link", { name: "JSON" }).click();
    const cmpJsonDownload = await cmpJsonPromise;
    expect(cmpJsonDownload.suggestedFilename()).toMatch(/^breakweft-compare-.*\.json$/);

    // 8. Verify optional Gemini insight fails gracefully offline (no API key)
    await page.getByRole("button", { name: "Analyze Candidate" }).click();
    await expect(page.getByText(/GEMINI_API_KEY is not configured/)).toBeVisible({ timeout: 5_000 });

    // 9. Verify History tab, replay badge, reset button & capture History
    await page.getByRole("button", { name: "History" }).click();
    await expect(page.getByRole("heading", { name: /Run History/ })).toBeVisible();
    await expect(page.getByText("demo-payment-delay").first()).toBeVisible();
    await expect(page.getByText("replay").first()).toBeVisible();
    await expect(page.getByText("e2e-cancel-check").first()).toBeVisible();
    await saveShot(page, "run-history.png");

    // 10. Verify Reset Faults control succeeds
    await page.getByRole("button", { name: "Reset Faults" }).click();
    await expect(page.getByText("sandbox healthy")).toBeVisible();
  });
});
