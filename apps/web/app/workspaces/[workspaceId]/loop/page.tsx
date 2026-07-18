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
import { RequireSignedIn, useApiAuth } from "@/lib/auth";

type LoopRun = components["schemas"]["LoopRunOut"];
type WeaknessReport = components["schemas"]["WeaknessReportOut"];
type Proposal = components["schemas"]["ProposalOut"];
type Billing = components["schemas"]["BillingOut"];

/** The kernel GateDecision, as stored verbatim on a finished run. */
type Verdict = {
  verdict: "promote" | "queue_for_human" | "reject";
  changed_keys: string[];
  promote: boolean;
  p_value: number;
  mean_delta: number;
  quality_significant: boolean;
  canon_regressions: string[];
  budget_latency_pass: boolean;
  budget_cost_pass: boolean;
  candidate_median_latency_ms: number;
  candidate_median_cost_usd: number;
  incumbent_mean_quality: number;
  candidate_mean_quality: number;
  item_count: number;
  reasons: string[];
};

const api = createApiClient(
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000",
);

const ACTIVE_STATUSES = new Set(["pending", "running"]);

function StatusBadge({ status }: { status: string }) {
  const tone =
    status === "promoted"
      ? "bg-emerald-100 text-emerald-800"
      : status === "queued_for_human" || status === "pending_review"
        ? "bg-violet-100 text-violet-800"
        : status === "rejected"
          ? "bg-amber-100 text-amber-800"
          : status === "aborted" || status === "error"
            ? "bg-red-100 text-red-800"
            : ACTIVE_STATUSES.has(status)
              ? "bg-blue-100 text-blue-800"
              : "bg-muted text-muted-foreground";
  return <span className={`rounded px-1.5 py-0.5 font-mono text-xs ${tone}`}>{status}</span>;
}

function VerdictDetail({ verdict }: { verdict: Verdict }) {
  return (
    <div className="mt-2 space-y-1 rounded border p-2 text-xs">
      <p>
        verdict: <span className="font-mono font-semibold">{verdict.verdict}</span>
        {verdict.changed_keys.length > 0 && (
          <>
            {" "}
            · changed: <span className="font-mono">{verdict.changed_keys.join(", ")}</span>
          </>
        )}
      </p>
      <p>
        quality: mean {verdict.incumbent_mean_quality.toFixed(3)} →{" "}
        {verdict.candidate_mean_quality.toFixed(3)} (Δ {verdict.mean_delta >= 0 ? "+" : ""}
        {verdict.mean_delta.toFixed(4)}) · p = {verdict.p_value.toFixed(4)} ·{" "}
        {verdict.quality_significant ? "significant" : "not significant"} · n ={" "}
        {verdict.item_count}
      </p>
      <p>
        budgets (post warm-up, never bootstrap inputs): latency median{" "}
        {verdict.candidate_median_latency_ms.toFixed(0)} ms{" "}
        {verdict.budget_latency_pass ? "✓" : "✗"} · cost median $
        {verdict.candidate_median_cost_usd.toFixed(5)} {verdict.budget_cost_pass ? "✓" : "✗"}
      </p>
      <p>
        canon:{" "}
        {verdict.canon_regressions.length === 0
          ? "zero regressions ✓"
          : `${verdict.canon_regressions.length} regression(s) ✗`}
      </p>
      <ul className="text-muted-foreground list-inside list-disc">
        {verdict.reasons.map((reason) => (
          <li key={reason}>{reason}</li>
        ))}
      </ul>
    </div>
  );
}

function RunRow({ run, workspaceId }: { run: LoopRun; workspaceId: string }) {
  const [open, setOpen] = useState(false);
  const verdict = run.verdict as Verdict | null;
  return (
    <li className="border-b last:border-b-0">
      <button
        className="hover:bg-accent flex w-full items-center gap-3 px-1 py-2 text-left"
        onClick={() => setOpen((value) => !value)}
      >
        <div className="min-w-0 flex-1">
          <p className="text-sm">
            {new Date(run.created_at).toLocaleString()}
            {run.incumbent_version != null && <> · incumbent v{run.incumbent_version}</>}
            {run.promoted_version != null && (
              <span className="text-emerald-700"> → promoted v{run.promoted_version}</span>
            )}
          </p>
          {run.evaluator_config_hash && (
            <p className="text-muted-foreground text-xs">
              evaluator <span className="font-mono">{run.evaluator_config_hash.slice(0, 12)}…</span>
            </p>
          )}
        </div>
        <StatusBadge status={run.status} />
      </button>
      {open && (
        <div className="px-1 pb-3">
          {run.error && <p className="text-destructive text-xs">{run.error}</p>}
          {verdict && <VerdictDetail verdict={verdict} />}
          {run.promoted_version != null && (
            <p className="mt-1 text-xs">
              <Link
                href={`/workspaces/${workspaceId}/harness`}
                className="text-muted-foreground hover:underline"
              >
                View harness history (rollback is one click) →
              </Link>
            </p>
          )}
        </div>
      )}
    </li>
  );
}

function WeaknessRow({ report }: { report: WeaknessReport }) {
  const [open, setOpen] = useState(false);
  return (
    <li className="border-b last:border-b-0">
      <button
        className="hover:bg-accent flex w-full items-center gap-3 px-1 py-2 text-left"
        onClick={() => setOpen((value) => !value)}
      >
        <div className="min-w-0 flex-1">
          <p className="text-sm">
            <span className="font-mono text-xs">{report.kind}</span> · harness v
            {report.harness_version}
          </p>
          <p className="text-muted-foreground truncate text-xs">{report.summary}</p>
        </div>
        <span className="text-muted-foreground text-xs">
          {report.exemplars.length} exemplar(s)
        </span>
      </button>
      {open && (
        <ul className="space-y-1 px-1 pb-3">
          {report.exemplars.map((exemplar, index) => {
            const example = exemplar as {
              query_text?: string;
              correction?: string | null;
              missed_source?: string | null;
            };
            return (
              <li key={index} className="rounded border p-2 text-xs">
                <p>{example.query_text}</p>
                {example.correction && (
                  <p className="text-muted-foreground">correction: {example.correction}</p>
                )}
                {example.missed_source && (
                  <p className="text-muted-foreground">missed source: {example.missed_source}</p>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </li>
  );
}

function ProposalRow({
  proposal,
  canReview,
  onApprove,
  onReject,
}: {
  proposal: Proposal;
  canReview: boolean;
  onApprove: (id: string) => void;
  onReject: (id: string) => void;
}) {
  const changes = proposal.changes as { key?: string }[];
  return (
    <li className="flex items-center gap-3 border-b px-1 py-2 last:border-b-0">
      <div className="min-w-0 flex-1">
        <p className="text-sm">
          {changes.map((change) => change.key).join(", ")} · base v{proposal.base_version}
        </p>
        <p className="text-muted-foreground truncate text-xs">{proposal.rationale}</p>
      </div>
      {proposal.status === "pending_review" && canReview && (
        <>
          <Button
            variant="outline"
            className="h-8 px-2 text-xs"
            onClick={() => onApprove(proposal.id)}
          >
            Approve &amp; activate
          </Button>
          <Button
            variant="ghost"
            className="h-8 px-2 text-xs"
            onClick={() => onReject(proposal.id)}
          >
            Reject
          </Button>
        </>
      )}
      <StatusBadge status={proposal.status} />
    </li>
  );
}

function LoopPanel({ workspaceId }: { workspaceId: string }) {
  const { getHeaders } = useApiAuth();
  const [runs, setRuns] = useState<LoopRun[] | null>(null);
  const [reports, setReports] = useState<WeaknessReport[] | null>(null);
  const [proposals, setProposals] = useState<Proposal[] | null>(null);
  const [billing, setBilling] = useState<Billing | null>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const headers = await getHeaders();
      const path = { path: { workspace_id: workspaceId } };
      const [runsRes, reportsRes, proposalsRes, billingRes] = await Promise.all([
        api.GET("/workspaces/{workspace_id}/loop/runs", { params: path, headers }),
        api.GET("/workspaces/{workspace_id}/weakness-reports", { params: path, headers }),
        api.GET("/workspaces/{workspace_id}/proposals", { params: path, headers }),
        api.GET("/billing", { headers }),
      ]);
      if (!runsRes.data || !reportsRes.data || !proposalsRes.data || !billingRes.data) {
        setError("API error while loading the loop page");
        return;
      }
      setRuns(runsRes.data);
      setReports(reportsRes.data);
      setProposals(proposalsRes.data);
      setBilling(billingRes.data);
      setError(null);
    } catch {
      setError("API unreachable — is `make dev` running?");
    }
  }, [getHeaders, workspaceId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // A run executes on the worker; poll while one is in flight.
  const hasActiveRun = (runs ?? []).some((run) => ACTIVE_STATUSES.has(run.status));
  // The review workflow is Team's feature; below Team the queue renders as
  // an invitation instead of buttons that would only 402.
  const canReview = billing?.plan.review_proposals ?? false;
  useEffect(() => {
    if (!hasActiveRun) return;
    const timer = setInterval(() => void refresh(), 4000);
    return () => clearInterval(timer);
  }, [hasActiveRun, refresh]);

  const approveProposal = async (proposalId: string) => {
    const { response } = await api.POST(
      "/workspaces/{workspace_id}/proposals/{proposal_id}/approve",
      {
        params: { path: { workspace_id: workspaceId, proposal_id: proposalId } },
        headers: await getHeaders(),
      },
    );
    if (response.status === 409) {
      setError("This proposal can no longer be approved (already handled, or the workspace moved on).");
    }
    await refresh();
  };

  const rejectProposal = async (proposalId: string) => {
    await api.POST("/workspaces/{workspace_id}/proposals/{proposal_id}/reject", {
      params: { path: { workspace_id: workspaceId, proposal_id: proposalId } },
      headers: await getHeaders(),
    });
    await refresh();
  };

  const startRun = async () => {
    setStarting(true);
    try {
      const { data, response } = await api.POST("/workspaces/{workspace_id}/loop/run", {
        params: { path: { workspace_id: workspaceId } },
        headers: await getHeaders(),
      });
      if (!data) {
        setError(
          response.status === 409
            ? "A loop run is already in progress."
            : `API returned ${response.status} while starting the run`,
        );
      } else {
        setError(null);
      }
    } finally {
      setStarting(false);
      await refresh();
    }
  };

  return (
    <>
      <Card className="w-full max-w-3xl">
        <CardHeader>
          <CardTitle className="text-lg">Self-improvement loop</CardTitle>
          <CardDescription>
            Mine weaknesses from traces, propose a bounded harness change, validate it in the
            arena (interleaved paired replays), and promote only what the sealed gate passes:
            significant quality gain, zero canon regressions, budgets intact.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Button className="mb-4" disabled={starting || hasActiveRun} onClick={startRun}>
            {hasActiveRun ? "Run in progress…" : starting ? "Starting…" : "Run the loop"}
          </Button>
          {error && <p className="text-destructive mb-2 text-sm">{error}</p>}
          {runs === null ? (
            <p className="text-muted-foreground text-sm">Loading…</p>
          ) : runs.length === 0 ? (
            <p className="text-muted-foreground text-sm">
              No runs yet. The loop needs traces (ask questions, leave feedback) and ideally a
              golden set to validate against.
            </p>
          ) : (
            <ul>
              {runs.map((run) => (
                <RunRow key={run.id} run={run} workspaceId={workspaceId} />
              ))}
            </ul>
          )}
        </CardContent>
      </Card>

      <Card className="w-full max-w-3xl">
        <CardHeader>
          <CardTitle className="text-lg">Weakness reports</CardTitle>
          <CardDescription>
            What the miner found. Exemplars are snapshots — they outlive the traces they came
            from.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {reports === null ? (
            <p className="text-muted-foreground text-sm">Loading…</p>
          ) : reports.length === 0 ? (
            <p className="text-muted-foreground text-sm">No weaknesses mined yet.</p>
          ) : (
            <ul>
              {reports.map((report) => (
                <WeaknessRow key={report.id} report={report} />
              ))}
            </ul>
          )}
        </CardContent>
      </Card>

      <Card className="w-full max-w-3xl">
        <CardHeader>
          <CardTitle className="text-lg">Proposals</CardTitle>
          <CardDescription>
            Bounded by the schema whitelist and the inert-knob sidecar; judged only by the
            sealed evaluator. Knob-only wins land themselves; prompt and provider/model
            changes wait here for a human — the tier is decided inside the sealed gate.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {proposals === null ? (
            <p className="text-muted-foreground text-sm">Loading…</p>
          ) : proposals.length === 0 ? (
            <p className="text-muted-foreground text-sm">No proposals yet.</p>
          ) : (
            <>
              {proposals.some((proposal) => proposal.status === "pending_review") && (
                <div className="mb-4 scroll-mt-16" id="review-queue">
                  {canReview ? (
                    <p className="mb-1 text-sm font-medium">
                      Review queue — arena-validated, awaiting a human
                    </p>
                  ) : (
                    // An invitation, never breakage: the queued proposal IS
                    // the product working — Team is how a human lands it.
                    <div
                      className="mb-2 rounded border border-violet-200 bg-violet-50/70 p-3"
                      data-testid="queue-upsell"
                    >
                      <p className="text-sm font-medium">
                        ✨ Your loop drafted an improvement — Team unlocks review
                      </p>
                      <p className="text-muted-foreground mt-1 text-xs">
                        The arena already validated it (significant quality win, zero canon
                        regressions, budgets intact). The sealed gate parks prompt and
                        provider changes for a human — approving them is the Team plan&apos;s
                        human-gate workflow.
                      </p>
                      <Link
                        href="/billing"
                        className="mt-2 inline-flex h-8 items-center rounded-md bg-violet-600 px-3 text-xs font-medium text-white hover:bg-violet-700"
                      >
                        See the Team plan →
                      </Link>
                    </div>
                  )}
                  <ul className="rounded border border-violet-200 bg-violet-50/50">
                    {proposals
                      .filter((proposal) => proposal.status === "pending_review")
                      .map((proposal) => (
                        <ProposalRow
                          key={proposal.id}
                          proposal={proposal}
                          canReview={canReview}
                          onApprove={approveProposal}
                          onReject={rejectProposal}
                        />
                      ))}
                  </ul>
                </div>
              )}
              <ul>
                {proposals
                  .filter((proposal) => proposal.status !== "pending_review")
                  .map((proposal) => (
                    <ProposalRow
                      key={proposal.id}
                      proposal={proposal}
                      canReview={canReview}
                      onApprove={approveProposal}
                      onReject={rejectProposal}
                    />
                  ))}
              </ul>
            </>
          )}
        </CardContent>
      </Card>
    </>
  );
}

export default function LoopPage() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  return (
    <main className="flex min-h-screen flex-col items-center gap-4 p-8 pt-16">
      <div className="w-full max-w-3xl">
        <Link href="/workspaces" className="text-muted-foreground text-sm hover:underline">
          ← Workspaces
        </Link>
      </div>
      <RequireSignedIn>
        <LoopPanel workspaceId={workspaceId} />
      </RequireSignedIn>
    </main>
  );
}
