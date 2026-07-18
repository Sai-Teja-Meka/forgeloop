import fs from "node:fs";
import path from "node:path";

import { expect, test } from "@playwright/test";

/** Ids written by global-setup after seeding the dev database. */
const seed: { workspace_id: string; stasis_workspace_id: string } = JSON.parse(
  fs.readFileSync(path.join(__dirname, ".seed.json"), "utf-8"),
);

test("timeline ticks, tick evidence, queue approval, version increment", async ({ page }) => {
  await page.goto(`/workspaces/${seed.workspace_id}/evolution`);

  // The clock reads v2 and the timeline has exactly two ticks (v1 genesis + v2).
  await expect(page.getByTestId("evolution-clock")).toHaveText("v2");
  await expect(page.getByTestId("evolution-tick")).toHaveCount(2);

  // Open the v2 tick card: diff, why, and arena evidence become visible.
  await page
    .getByTestId("evolution-tick")
    .filter({ hasText: "retrieval.top_k" })
    .getByRole("button")
    .click();
  await expect(page.getByText("What changed", { exact: true })).toBeVisible();
  await expect(page.getByText("5 → 10")).toBeVisible();
  await expect(page.getByText(/p = 0\.0005/)).toBeVisible();
  await expect(page.getByText(/named a missed source/).first()).toBeVisible();

  // The single review-queue surface lives on the Loop page; Evolution links to it.
  // Generous timeout: `next dev` compiles the Loop route on first visit.
  await page.getByTestId("queue-link").click();
  await expect(page).toHaveURL(
    new RegExp(`/workspaces/${seed.workspace_id}/loop#review-queue$`),
    { timeout: 30_000 },
  );
  await expect(page.locator("#review-queue")).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: "Approve & activate" }).click();

  // The queue entry is consumed...
  await expect(page.locator("#review-queue")).toHaveCount(0);

  // ...and back on Evolution, time has ticked: v3, three cards, human-approved.
  await page.goto(`/workspaces/${seed.workspace_id}/evolution`);
  await expect(page.getByTestId("evolution-clock")).toHaveText("v3");
  await expect(page.getByTestId("evolution-tick")).toHaveCount(3);
  await expect(
    page.getByTestId("evolution-tick").filter({ hasText: "human-approved" }),
  ).toHaveCount(1);
});

test("stasis state is designed, not blank", async ({ page }) => {
  await page.goto(`/workspaces/${seed.stasis_workspace_id}/evolution`);
  await expect(page.getByTestId("stasis-banner")).toBeVisible();
  await expect(page.getByText("Time is standing still")).toBeVisible();
  await expect(page.getByText("Add golden items")).toBeVisible();
});

test("zero state is designed, not blank", async ({ page, request }) => {
  const created = await request.post("http://localhost:8000/workspaces", {
    data: { name: `Evolution Zero ${Date.now()}`, mode: "docs_qa" },
  });
  expect(created.ok()).toBeTruthy();
  const { id } = await created.json();

  await page.goto(`/workspaces/${id}/evolution`);
  await expect(page.getByTestId("evolution-zero-state")).toBeVisible();
  await expect(page.getByText("v1 is the beginning of time")).toBeVisible();
  await expect(page.getByTestId("evolution-clock")).toHaveText("v1");
});
