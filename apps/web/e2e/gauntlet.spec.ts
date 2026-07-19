import { expect, test, type APIRequestContext } from "@playwright/test";

/**
 * The golden journey over the REAL stack (API + arq worker + canned provider +
 * fastembed): create workspace -> upload doc -> query with citations ->
 * thumbs-down -> run loop -> approve the queued proposal -> see the version
 * tick. The web app is an admin console with no upload/query composer, so
 * those steps go through the browser's API request context (dev-bypass, same
 * org_dev the UI runs as); everything with a page is driven through the UI.
 */

const API = "http://localhost:8000";

async function poll<T>(fn: () => Promise<T | null>, timeoutMs = 60_000): Promise<T> {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const result = await fn();
    if (result !== null) return result;
    if (Date.now() > deadline) throw new Error("timed out waiting for a condition");
    await new Promise((r) => setTimeout(r, 500));
  }
}

async function apiJson(
  request: APIRequestContext,
  method: "get" | "post",
  url: string,
  body?: unknown,
) {
  const response = await request[method](url, body === undefined ? {} : { data: body });
  expect(response.ok(), `${method.toUpperCase()} ${url} -> ${response.status()}`).toBeTruthy();
  return response.json();
}

// Cold worker + fastembed ingest + a full arena loop is legitimately slower
// than the default per-test budget.
test.setTimeout(180_000);

test("golden journey: upload, cite, downvote, loop, approve, version tick", async ({
  page,
  request,
}) => {
  // 1. Create the workspace through the UI.
  await page.goto("/workspaces");
  const name = `Gauntlet ${Date.now()}`;
  await page.getByPlaceholder("New workspace name").fill(name);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page.getByText(name)).toBeVisible();

  const workspaces = await apiJson(request, "get", `${API}/workspaces`);
  const workspace = workspaces.find((w: { name: string }) => w.name === name);
  expect(workspace, "created workspace is visible to the API").toBeTruthy();
  const id: string = workspace.id;

  // 2. Upload a document (no UI door) and wait for the worker to ingest it.
  const upload = await request.post(`${API}/workspaces/${id}/documents`, {
    multipart: {
      file: {
        name: "manual.txt",
        mimeType: "text/plain",
        buffer: Buffer.from(
          "The reactor is grounded in the retrieved data and powers the station.",
        ),
      },
    },
  });
  expect(upload.status()).toBe(202);
  const documentId = (await upload.json()).id;
  await poll(async () => {
    const doc = await apiJson(request, "get", `${API}/workspaces/${id}/documents/${documentId}`);
    if (doc.status === "ready") return doc;
    expect(doc.status, `ingest failed: ${doc.error}`).not.toBe("failed");
    return null;
  });

  // 3. Query — and see a citation come back.
  const answer = await apiJson(request, "post", `${API}/workspaces/${id}/query`, {
    question: "How is the station powered?",
  });
  expect(answer.citations.length, "the answer cites its evidence").toBeGreaterThan(0);

  // Golden set (arena mass — the gate needs >= 5 paired replays). The grounded
  // answer contains "grounded"; the incumbent's does not, so the loop has a
  // real deterministic delta to promote.
  for (let i = 0; i < 5; i++) {
    await apiJson(request, "post", `${API}/workspaces/${id}/golden-items`, {
      question: `Is fact ${i} grounded?`,
      expected_facts: ["grounded"],
    });
  }

  // 4. Thumbs-down the traced answer, with a correction (-> wrong_answer).
  const traces = await poll(async () => {
    const rows = await apiJson(request, "get", `${API}/workspaces/${id}/traces`);
    return rows.length > 0 ? rows : null;
  });
  await apiJson(request, "post", `${API}/traces/${traces[0].id}/feedback`, {
    rating: "down",
    correction: "must ground every claim",
  });

  // 5. Run the loop through the UI.
  await page.goto(`/workspaces/${id}/loop`);
  await page.getByRole("button", { name: "Run the loop" }).click();

  // The prompt-tier proposal (grounding rule) queues for a human. Wait on the
  // API for that terminal state (worker-driven), then reload so the queue is
  // rendered regardless of the page's own poll cadence.
  await poll(async () => {
    const proposals = await apiJson(request, "get", `${API}/workspaces/${id}/proposals`);
    return proposals.some((p: { status: string }) => p.status === "pending_review")
      ? proposals
      : null;
  });

  // 6. Approve it in the UI.
  await page.reload();
  const reviewQueue = page.locator("#review-queue");
  await expect(reviewQueue).toBeVisible({ timeout: 30_000 });
  await reviewQueue.getByRole("button", { name: "Approve & activate" }).click();

  // 7. The workspace's harness version ticks from v1 to v2.
  await poll(async () => {
    const active = await apiJson(request, "get", `${API}/workspaces/${id}/harness`);
    return active.version === 2 ? active : null;
  });
  await page.goto(`/workspaces/${id}/harness`);
  await expect(page.getByText("Active harness — version 2")).toBeVisible();
});
