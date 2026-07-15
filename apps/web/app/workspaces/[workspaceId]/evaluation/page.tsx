"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { createApiClient, type components } from "@forgeloop/schemas";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { RequireSignedIn, useApiAuth } from "@/lib/auth";

type GoldenItem = components["schemas"]["GoldenItemOut"];
type ReportSummary = components["schemas"]["EvalReportSummaryOut"];
type Report = components["schemas"]["EvalReportOut"];

const api = createApiClient(
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000",
);

/** Split a textarea into trimmed, non-empty lines (one fact per line). */
function lines(text: string): string[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
}

function OriginBadge({ origin }: { origin: GoldenItem["origin"] }) {
  const label =
    origin === "manual" ? "manual" : origin === "canonized_up" ? "▲ canonized" : "▼ regression";
  return <span className="text-muted-foreground font-mono text-xs">{label}</span>;
}

function GoldenItemRow({
  item,
  onConfirm,
  onDelete,
}: {
  item: GoldenItem;
  onConfirm: (id: string) => void;
  onDelete: (id: string) => void;
}) {
  return (
    <li className="flex items-start gap-3 border-b px-1 py-2 last:border-b-0">
      <div className="min-w-0 flex-1">
        <p className="text-sm">
          {item.question}
          {item.canon && (
            <span className="ml-2 rounded bg-amber-100 px-1 text-xs text-amber-800">canon</span>
          )}
        </p>
        <p className="text-muted-foreground truncate text-xs">
          <OriginBadge origin={item.origin} />
          {item.expected_facts.length > 0 && <> · expects: {item.expected_facts.join("; ")}</>}
          {item.forbidden_claims.length > 0 && <> · forbids: {item.forbidden_claims.join("; ")}</>}
        </p>
      </div>
      {item.status === "pending_review" && (
        <Button variant="outline" className="h-8 px-2 text-xs" onClick={() => onConfirm(item.id)}>
          Confirm
        </Button>
      )}
      <Button variant="ghost" className="h-8 px-2 text-xs" onClick={() => onDelete(item.id)}>
        Delete
      </Button>
    </li>
  );
}

function AddItemForm({ onAdd }: { onAdd: (body: object) => Promise<boolean> }) {
  const [question, setQuestion] = useState("");
  const [facts, setFacts] = useState("");
  const [forbidden, setForbidden] = useState("");
  const [canon, setCanon] = useState(false);
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    setBusy(true);
    const ok = await onAdd({
      question,
      expected_facts: lines(facts),
      forbidden_claims: lines(forbidden),
      canon,
    });
    if (ok) {
      setQuestion("");
      setFacts("");
      setForbidden("");
      setCanon(false);
    }
    setBusy(false);
  };

  const textareaClass =
    "border-input bg-background min-h-16 w-full rounded-md border px-3 py-2 text-sm";
  return (
    <div className="space-y-2 border-t pt-4">
      <p className="text-sm font-medium">Add a golden item</p>
      <Input
        placeholder="Question the workspace must answer well"
        value={question}
        onChange={(e) => setQuestion(e.target.value)}
      />
      <textarea
        className={textareaClass}
        placeholder="Expected facts — one per line (must appear in the answer)"
        value={facts}
        onChange={(e) => setFacts(e.target.value)}
      />
      <textarea
        className={textareaClass}
        placeholder="Forbidden claims — one per line (must NOT appear)"
        value={forbidden}
        onChange={(e) => setForbidden(e.target.value)}
      />
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={canon} onChange={(e) => setCanon(e.target.checked)} />
        Canon (future promotions must never regress on this item)
      </label>
      <Button disabled={busy || question.trim() === ""} onClick={submit}>
        Add golden item
      </Button>
    </div>
  );
}

function ScoreBadge({ score }: { score: number }) {
  const tone =
    score >= 0.8 ? "text-emerald-600" : score >= 0.5 ? "text-amber-600" : "text-red-600";
  return <span className={`font-mono text-sm font-semibold ${tone}`}>{score.toFixed(3)}</span>;
}

function ReportRow({
  report,
  expanded,
  onToggle,
  detail,
}: {
  report: ReportSummary;
  expanded: boolean;
  onToggle: (id: string) => void;
  detail: Report | null;
}) {
  return (
    <li className="border-b last:border-b-0">
      <button
        className="hover:bg-accent flex w-full items-center gap-3 px-1 py-2 text-left"
        onClick={() => onToggle(report.id)}
      >
        <div className="min-w-0 flex-1">
          <p className="text-sm">
            harness v{report.harness_version} · {report.item_count} items
          </p>
          <p className="text-muted-foreground text-xs">
            {new Date(report.created_at).toLocaleString()} · evaluator{" "}
            <span className="font-mono">{report.evaluator_config_hash.slice(0, 12)}…</span>
          </p>
        </div>
        <ScoreBadge score={report.overall_score} />
      </button>
      {expanded && detail && (
        <div className="space-y-2 px-1 pb-3">
          {detail.items.map((item) => (
            <div key={item.item_id} className="rounded border p-2">
              <div className="flex items-center gap-2">
                <p className="min-w-0 flex-1 truncate text-sm">{item.question}</p>
                <ScoreBadge score={item.item_score} />
              </div>
              <p className="text-muted-foreground text-xs">
                checks{" "}
                {Object.entries(item.checks)
                  .map(([name, pass]) => `${pass ? "✓" : "✗"} ${name}`)
                  .join(" · ")}
              </p>
              <p className="text-muted-foreground text-xs">
                judge {item.judge_score.toFixed(2)}
                {item.judge_reasons.length > 0 && <> — {item.judge_reasons.join("; ")}</>} ·{" "}
                {item.latency_ms} ms · ${item.cost_usd.toFixed(4)}
              </p>
            </div>
          ))}
        </div>
      )}
    </li>
  );
}

function EvaluationPanel({ workspaceId }: { workspaceId: string }) {
  const { getHeaders } = useApiAuth();
  const [items, setItems] = useState<GoldenItem[] | null>(null);
  const [reports, setReports] = useState<ReportSummary[] | null>(null);
  const [openReport, setOpenReport] = useState<Report | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const headers = await getHeaders();
      const path = { path: { workspace_id: workspaceId } };
      const [golden, history] = await Promise.all([
        api.GET("/workspaces/{workspace_id}/golden-items", { params: path, headers }),
        api.GET("/workspaces/{workspace_id}/eval-reports", { params: path, headers }),
      ]);
      if (!golden.data || !history.data) {
        setError("API error while loading the evaluation page");
        return;
      }
      setItems(golden.data);
      setReports(history.data);
      setError(null);
    } catch {
      setError("API unreachable — is `make dev` running?");
    }
  }, [getHeaders, workspaceId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const addItem = async (body: object) => {
    const { data, response } = await api.POST("/workspaces/{workspace_id}/golden-items", {
      params: { path: { workspace_id: workspaceId } },
      headers: await getHeaders(),
      body: body as never,
    });
    if (!data) {
      setError(`API returned ${response.status} while creating the item`);
      return false;
    }
    await refresh();
    return true;
  };

  const confirmItem = async (itemId: string) => {
    await api.POST("/workspaces/{workspace_id}/golden-items/{item_id}/confirm", {
      params: { path: { workspace_id: workspaceId, item_id: itemId } },
      headers: await getHeaders(),
      body: {},
    });
    await refresh();
  };

  const deleteItem = async (itemId: string) => {
    await api.DELETE("/workspaces/{workspace_id}/golden-items/{item_id}", {
      params: { path: { workspace_id: workspaceId, item_id: itemId } },
      headers: await getHeaders(),
    });
    await refresh();
  };

  const runEvaluation = async () => {
    setRunning(true);
    try {
      const { data, response } = await api.POST("/workspaces/{workspace_id}/evaluate", {
        params: { path: { workspace_id: workspaceId } },
        headers: await getHeaders(),
      });
      if (!data) {
        setError(
          response.status === 422
            ? "Nothing to evaluate — add at least one active golden item first."
            : `API returned ${response.status} while evaluating`,
        );
      } else {
        setOpenReport(data);
        setError(null);
      }
    } finally {
      setRunning(false);
      await refresh();
    }
  };

  const toggleReport = async (reportId: string) => {
    if (openReport?.id === reportId) {
      setOpenReport(null);
      return;
    }
    const { data } = await api.GET("/workspaces/{workspace_id}/eval-reports/{report_id}", {
      params: { path: { workspace_id: workspaceId, report_id: reportId } },
      headers: await getHeaders(),
    });
    if (data) setOpenReport(data);
  };

  const queue = (items ?? []).filter((i) => i.status === "pending_review");
  const active = (items ?? []).filter((i) => i.status === "active");

  return (
    <>
      <Card className="w-full max-w-3xl">
        <CardHeader>
          <CardTitle className="text-lg">Golden set</CardTitle>
          <CardDescription>
            The questions this workspace is graded on. Canonize a good trace, confirm regression
            drafts, or add items by hand — the sealed evaluator does the rest.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {error && <p className="text-destructive mb-2 text-sm">{error}</p>}
          {items === null ? (
            <p className="text-muted-foreground text-sm">Loading…</p>
          ) : (
            <>
              {queue.length > 0 && (
                <div className="mb-4">
                  <p className="mb-1 text-sm font-medium">
                    Review queue ({queue.length}) — thumbs-down drafts awaiting a human
                  </p>
                  <ul className="rounded border border-amber-200 bg-amber-50/50">
                    {queue.map((item) => (
                      <GoldenItemRow
                        key={item.id}
                        item={item}
                        onConfirm={confirmItem}
                        onDelete={deleteItem}
                      />
                    ))}
                  </ul>
                </div>
              )}
              {active.length === 0 ? (
                <p className="text-muted-foreground text-sm">
                  No golden items yet — add one below, or canonize a thumbs-up trace from the
                  Traces page.
                </p>
              ) : (
                <ul>
                  {active.map((item) => (
                    <GoldenItemRow
                      key={item.id}
                      item={item}
                      onConfirm={confirmItem}
                      onDelete={deleteItem}
                    />
                  ))}
                </ul>
              )}
            </>
          )}
          <AddItemForm onAdd={addItem} />
        </CardContent>
      </Card>

      <Card className="w-full max-w-3xl">
        <CardHeader>
          <CardTitle className="text-lg">Evaluation reports</CardTitle>
          <CardDescription>
            Each run replays the active golden set against the active harness. Reports with
            different evaluator hashes are never comparable — the hash is the judge&apos;s
            fingerprint.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Button className="mb-4" disabled={running} onClick={runEvaluation}>
            {running ? "Evaluating…" : "Run evaluation"}
          </Button>
          {reports === null ? (
            <p className="text-muted-foreground text-sm">Loading…</p>
          ) : reports.length === 0 ? (
            <p className="text-muted-foreground text-sm">No reports yet.</p>
          ) : (
            <ul>
              {reports.map((report) => (
                <ReportRow
                  key={report.id}
                  report={report}
                  expanded={openReport?.id === report.id}
                  onToggle={toggleReport}
                  detail={openReport}
                />
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </>
  );
}

export default function EvaluationPage() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  return (
    <main className="flex min-h-screen flex-col items-center gap-4 p-8 pt-16">
      <div className="w-full max-w-3xl">
        <Link href="/workspaces" className="text-muted-foreground text-sm hover:underline">
          ← Workspaces
        </Link>
      </div>
      <RequireSignedIn>
        <EvaluationPanel workspaceId={workspaceId} />
      </RequireSignedIn>
    </main>
  );
}
