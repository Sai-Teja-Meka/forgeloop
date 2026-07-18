"use client";

/**
 * The Evolution page — the demo screen. Time here is measured in version
 * ticks (validated improvements), never calendar dates; dates appear only as
 * small secondary labels. Read-only over existing APIs; the one review-queue
 * surface lives on the Loop page and is linked, never rebuilt.
 */

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { createApiClient, type components } from "@forgeloop/schemas";
import {
  CartesianGrid,
  LabelList,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  WEAKNESS_STAGES,
  heatmapCells,
  isStasis,
  proposalIdFromComment,
  scoreSeries,
  segmentByEvaluator,
  versionAuthor,
  type Author,
  type HeatmapCell,
  type ScorePoint,
} from "@/lib/evolution";
import { formatHarnessValue } from "@/lib/harness";
import { RequireSignedIn, useApiAuth } from "@/lib/auth";

type VersionOut = components["schemas"]["HarnessVersionOut"];
type LoopRun = components["schemas"]["LoopRunOut"];
type WeaknessReport = components["schemas"]["WeaknessReportOut"];
type Proposal = components["schemas"]["ProposalOut"];
type ReportSummary = components["schemas"]["EvalReportSummaryOut"];
type HarnessChange = components["schemas"]["HarnessChange"];

/** The kernel GateDecision as stored on a run — the tick's evidence. */
type Verdict = {
  verdict: string;
  changed_keys: string[];
  p_value: number;
  mean_delta: number;
  incumbent_mean_quality: number;
  candidate_mean_quality: number;
  item_count: number;
  canon_regressions: string[];
  budget_latency_pass: boolean;
  budget_cost_pass: boolean;
};

const api = createApiClient(
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000",
);

const ACTIVE_STATUSES = new Set(["pending", "running"]);

// Validated data-viz colors (dataviz skill, light surface): slot-1 blue for
// the single series; the same hue as a light→dark sequential ramp for the
// heatmap. Counts are always printed in the cell (relief rule).
const SERIES_BLUE = "#2a78d6";
const INK = "#0b0b0b";
const INK_SECONDARY = "#52514e";
const GRID_GRAY = "#e5e7eb";
const RAMP = ["#c9ddf3", "#8fbbe8", "#4f92dc", "#1b5eb2"] as const;

function rampIndex(exemplars: number): number {
  if (exemplars >= 7) return 3;
  if (exemplars >= 4) return 2;
  if (exemplars >= 2) return 1;
  return 0;
}

const AUTHOR_LABELS: Record<Author, string> = {
  loop: "loop",
  human: "human-approved",
  manual: "manual edit",
};

const AUTHOR_TONES: Record<Author, string> = {
  loop: "bg-emerald-100 text-emerald-800",
  human: "bg-violet-100 text-violet-800",
  manual: "bg-muted text-muted-foreground",
};

const AUTHOR_DOTS: Record<Author, string> = {
  loop: "bg-emerald-500",
  human: "bg-violet-500",
  manual: "bg-slate-400",
};

function AuthorBadge({ author }: { author: Author }) {
  return (
    <span className={`rounded px-1.5 py-0.5 font-mono text-xs ${AUTHOR_TONES[author]}`}>
      {AUTHOR_LABELS[author]}
    </span>
  );
}

/** Everything one tick card needs, joined from the read-only APIs. */
interface Tick {
  row: VersionOut;
  author: Author;
  changes: HarnessChange[];
  run: LoopRun | null;
  proposal: Proposal | null;
  weakness: WeaknessReport | null;
}

function joinTick(
  row: VersionOut,
  diffs: Map<number, HarnessChange[]>,
  runs: LoopRun[],
  proposals: Proposal[],
  weaknesses: WeaknessReport[],
): Tick {
  const author = versionAuthor(row);
  let run = runs.find((r) => r.promoted_version === row.version) ?? null;
  let proposal = run
    ? (proposals.find((p) => p.id === run?.proposal_id) ?? null)
    : null;
  if (!run && author === "human") {
    const proposalId = proposalIdFromComment(row.comment);
    proposal = proposals.find((p) => p.id === proposalId) ?? null;
    run = runs.find((r) => r.proposal_id === proposalId) ?? null;
  }
  const weaknessId = run?.weakness_report_id ?? proposal?.weakness_report_id;
  return {
    row,
    author,
    changes: diffs.get(row.version) ?? [],
    run,
    proposal,
    weakness: weaknesses.find((w) => w.id === weaknessId) ?? null,
  };
}

function DiffRows({ changes }: { changes: HarnessChange[] }) {
  return (
    <div className="space-y-1">
      {changes.map((change) => (
        <div key={change.key} className="rounded border p-2 text-xs">
          <p className="font-mono font-medium">{change.key}</p>
          <p className="text-muted-foreground whitespace-pre-wrap break-words">
            {formatHarnessValue(change.from_value)}{" "}
            <span className="text-foreground font-medium">→</span>{" "}
            {formatHarnessValue(change.to_value)}
          </p>
        </div>
      ))}
    </div>
  );
}

function TickEvidence({ run }: { run: LoopRun }) {
  const verdict = run.verdict as Verdict | null;
  if (!verdict) return null;
  return (
    <div className="text-muted-foreground space-y-0.5 text-xs">
      <p>
        arena: quality {verdict.incumbent_mean_quality.toFixed(3)} →{" "}
        {verdict.candidate_mean_quality.toFixed(3)} (Δ{" "}
        {verdict.mean_delta >= 0 ? "+" : ""}
        {verdict.mean_delta.toFixed(4)}) · p = {verdict.p_value.toFixed(4)} · n ={" "}
        {verdict.item_count}
      </p>
      <p>
        canon {verdict.canon_regressions.length === 0 ? "✓ zero regressions" : "✗"} · budgets{" "}
        {verdict.budget_latency_pass && verdict.budget_cost_pass ? "✓ within" : "✗"}
        {run.evaluator_config_hash && (
          <>
            {" "}
            · evaluator <span className="font-mono">{run.evaluator_config_hash.slice(0, 12)}…</span>
          </>
        )}
      </p>
    </div>
  );
}

function TickCard({ tick, active }: { tick: Tick; active: boolean }) {
  const [open, setOpen] = useState(false);
  const { row, author, changes, run, proposal, weakness } = tick;
  const genesis = row.parent_version == null;
  const summary = genesis
    ? "genesis — seeded from the mode template"
    : changes.map((change) => change.key).join(", ") || "no key-level changes";
  return (
    <li className="relative pl-6" data-testid="evolution-tick">
      <span
        className={`absolute left-0 top-4 h-3 w-3 rounded-full border-2 border-white ${
          genesis ? "bg-slate-300" : AUTHOR_DOTS[author]
        }`}
      />
      <div className={`mb-3 rounded-lg border ${active ? "ring-primary/30 ring-2" : ""}`}>
        <button
          className="hover:bg-accent flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left"
          onClick={() => setOpen((value) => !value)}
        >
          <span className="font-mono text-base font-semibold">v{row.version}</span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm">{summary}</p>
          </div>
          {active && (
            <span className="rounded bg-emerald-100 px-1.5 py-0.5 font-mono text-xs text-emerald-800">
              active
            </span>
          )}
          {!genesis && <AuthorBadge author={author} />}
          <span className="text-muted-foreground text-xs">
            {new Date(row.created_at).toLocaleDateString()}
          </span>
        </button>
        {open && (
          <div className="space-y-3 border-t px-3 py-3">
            {genesis ? (
              <p className="text-muted-foreground text-sm">
                {row.comment ?? "The beginning of time for this workspace."} Every later tick is
                a validated improvement on this baseline.
              </p>
            ) : (
              <>
                <div>
                  <p className="mb-1 text-xs font-medium uppercase tracking-wide">What changed</p>
                  <DiffRows changes={changes} />
                </div>
                {(weakness || proposal) && (
                  <div>
                    <p className="mb-1 text-xs font-medium uppercase tracking-wide">Why</p>
                    {weakness && (
                      <p className="text-muted-foreground text-xs">
                        weakness <span className="font-mono">{weakness.kind}</span> —{" "}
                        {weakness.summary}
                      </p>
                    )}
                    {proposal && (
                      <p className="text-muted-foreground text-xs">{proposal.rationale}</p>
                    )}
                  </div>
                )}
                {run && (
                  <div>
                    <p className="mb-1 text-xs font-medium uppercase tracking-wide">Evidence</p>
                    <TickEvidence run={run} />
                  </div>
                )}
                {author === "manual" && (
                  <p className="text-muted-foreground text-xs">
                    Edited by hand{row.comment ? ` — ${row.comment}` : ""}. No arena evidence:
                    humans may move the clock without a trial.
                  </p>
                )}
              </>
            )}
          </div>
        )}
      </div>
    </li>
  );
}

function ScoreCurve({ series }: { series: ScorePoint[] }) {
  if (series.length === 0) {
    return (
      <p className="text-muted-foreground text-sm">
        No evaluation reports yet — run an evaluation on the Evaluation page and the curve
        starts here.
      </p>
    );
  }
  // The kernel refuses to compare scores from different judges
  // (assert_comparable); the curve must not draw a stroke that implies it.
  // Each evaluator_config_hash gets its own disconnected segment, and a
  // dashed mark stands where the judge changed.
  const { data, segmentKeys, breaks } = segmentByEvaluator(series);
  return (
    <div className="space-y-1">
      <ResponsiveContainer width="100%" height={240}>
        <LineChart data={data} margin={{ top: 24, right: 24, left: 0, bottom: 4 }}>
          <CartesianGrid stroke={GRID_GRAY} vertical={false} />
          <XAxis
            dataKey="label"
            tickLine={false}
            axisLine={{ stroke: GRID_GRAY }}
            tick={{ fill: INK_SECONDARY, fontSize: 12 }}
          />
          <YAxis
            domain={[0, 1]}
            ticks={[0, 0.25, 0.5, 0.75, 1]}
            tickLine={false}
            axisLine={false}
            tick={{ fill: INK_SECONDARY, fontSize: 12 }}
            width={36}
          />
          <Tooltip
            cursor={{ stroke: GRID_GRAY }}
            formatter={(value) => [Number(value).toFixed(3), "eval score"]}
            contentStyle={{ fontSize: 12, borderRadius: 6, borderColor: GRID_GRAY }}
          />
          {breaks.map((label) => (
            <ReferenceLine
              key={label}
              x={label}
              stroke={INK_SECONDARY}
              strokeDasharray="4 4"
              label={{
                value: "judge changed",
                position: "top",
                fill: INK_SECONDARY,
                fontSize: 10,
              }}
            />
          ))}
          {segmentKeys.map((key) => (
            <Line
              key={key}
              type="monotone"
              dataKey={key}
              stroke={SERIES_BLUE}
              strokeWidth={2}
              dot={{ r: 4, fill: "#ffffff", stroke: SERIES_BLUE, strokeWidth: 2 }}
              activeDot={{ r: 5 }}
              isAnimationActive={false}
            >
              <LabelList
                dataKey={key}
                position="top"
                formatter={(value: unknown) => Number(value).toFixed(2)}
                fill={INK_SECONDARY}
                fontSize={11}
              />
            </Line>
          ))}
        </LineChart>
      </ResponsiveContainer>
      {breaks.length > 0 && (
        <p className="text-muted-foreground text-xs">
          Dashed marks: the evaluator changed there — scores on either side come from
          different judges and are never comparable.
        </p>
      )}
    </div>
  );
}

function WeaknessHeatmap({ cells }: { cells: HeatmapCell[] }) {
  if (cells.length === 0) {
    return (
      <p className="text-muted-foreground text-sm">
        No weaknesses mined yet — a clean ledger, or an unexamined one. Ask questions, leave
        feedback, run the loop.
      </p>
    );
  }
  const kinds = [...new Set(cells.map((cell) => cell.kind))].sort();
  const byKey = new Map(cells.map((cell) => [`${cell.kind}\0${cell.stage}`, cell]));
  return (
    <div className="space-y-2">
      <div
        className="grid gap-[2px] text-xs"
        style={{ gridTemplateColumns: `8rem repeat(${WEAKNESS_STAGES.length}, minmax(0, 1fr))` }}
      >
        <span />
        {WEAKNESS_STAGES.map((stage) => (
          <span key={stage} className="text-muted-foreground px-1 text-center">
            {stage}
          </span>
        ))}
        {kinds.map((kind) => (
          <div key={kind} className="contents">
            <span className="text-muted-foreground truncate pr-2 font-mono leading-7">{kind}</span>
            {WEAKNESS_STAGES.map((stage) => {
              const cell = byKey.get(`${kind}\0${stage}`);
              if (!cell) {
                return <span key={stage} className="bg-muted/40 h-7 rounded-sm" />;
              }
              const index = rampIndex(cell.exemplars);
              return (
                <span
                  key={stage}
                  className="flex h-7 items-center justify-center rounded-sm font-medium"
                  style={{
                    backgroundColor: RAMP[index],
                    color: index >= 2 ? "#ffffff" : INK,
                  }}
                  title={`${cell.exemplars} exemplar(s) across ${cell.reports} report(s)`}
                >
                  {cell.exemplars}
                </span>
              );
            })}
          </div>
        ))}
      </div>
      <p className="text-muted-foreground flex items-center gap-2 text-xs">
        exemplars:
        {RAMP.map((color, index) => (
          <span key={color} className="flex items-center gap-1">
            <span className="inline-block h-3 w-3 rounded-sm" style={{ backgroundColor: color }} />
            {["1", "2–3", "4–6", "7+"][index]}
          </span>
        ))}
      </p>
    </div>
  );
}

function StasisBanner({ workspaceId }: { workspaceId: string }) {
  return (
    <Card className="w-full max-w-3xl border-slate-300 bg-slate-50" data-testid="stasis-banner">
      <CardContent className="pt-6">
        <p className="text-sm font-medium">⏸ Time is standing still</p>
        <p className="text-muted-foreground mt-1 text-sm">
          The last runs of the loop produced no promotion — and here, no improvement means no
          time passes. That is the deal. Ways to restart the clock:
        </p>
        <ul className="text-muted-foreground mt-2 list-inside list-disc space-y-1 text-sm">
          <li>
            <Link href={`/workspaces/${workspaceId}/evaluation`} className="underline">
              Add golden items
            </Link>{" "}
            — more evidence makes real wins statistically visible.
          </li>
          <li>Enable shadow sampling to gather more traces per query (not yet available).</li>
          <li>
            Widen the mutable keys — inert knobs (rewrite, rerank, hybrid) join the search space
            as their implementations land.
          </li>
        </ul>
      </CardContent>
    </Card>
  );
}

function ZeroState({ workspaceId }: { workspaceId: string }) {
  return (
    <Card className="w-full max-w-3xl" data-testid="evolution-zero-state">
      <CardContent className="pt-6">
        <p className="text-sm font-medium">v1 is the beginning of time</p>
        <p className="text-muted-foreground mt-1 text-sm">
          Nothing has evolved yet — the clock ticks only when a validated improvement lands. To
          make time move:
        </p>
        <ol className="text-muted-foreground mt-2 list-inside list-decimal space-y-1 text-sm">
          <li>Upload documents and ask questions, so the ledger fills with traces.</li>
          <li>
            Leave feedback (
            <Link href={`/workspaces/${workspaceId}/traces`} className="underline">
              Traces
            </Link>
            ) and grow a golden set (
            <Link href={`/workspaces/${workspaceId}/evaluation`} className="underline">
              Evaluation
            </Link>
            ).
          </li>
          <li>
            <Link href={`/workspaces/${workspaceId}/loop`} className="underline">
              Run the loop
            </Link>{" "}
            — it mines, proposes, and must prove any change in the arena.
          </li>
        </ol>
      </CardContent>
    </Card>
  );
}

function EvolutionPanel({ workspaceId }: { workspaceId: string }) {
  const { getHeaders } = useApiAuth();
  const [versions, setVersions] = useState<VersionOut[] | null>(null);
  const [diffs, setDiffs] = useState<Map<number, HarnessChange[]>>(new Map());
  const [runs, setRuns] = useState<LoopRun[]>([]);
  const [weaknesses, setWeaknesses] = useState<WeaknessReport[]>([]);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [reports, setReports] = useState<ReportSummary[]>([]);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const headers = await getHeaders();
      const path = { path: { workspace_id: workspaceId } };
      const [versionsRes, runsRes, weaknessRes, proposalsRes, reportsRes] = await Promise.all([
        api.GET("/workspaces/{workspace_id}/harness/versions", { params: path, headers }),
        api.GET("/workspaces/{workspace_id}/loop/runs", { params: path, headers }),
        api.GET("/workspaces/{workspace_id}/weakness-reports", { params: path, headers }),
        api.GET("/workspaces/{workspace_id}/proposals", { params: path, headers }),
        api.GET("/workspaces/{workspace_id}/eval-reports", { params: path, headers }),
      ]);
      if (
        !versionsRes.data ||
        !runsRes.data ||
        !weaknessRes.data ||
        !proposalsRes.data ||
        !reportsRes.data
      ) {
        setError("API error while loading the evolution page");
        return;
      }
      // One key-level diff per non-genesis tick, against its parent.
      const diffEntries = await Promise.all(
        versionsRes.data
          .filter((row) => row.parent_version != null)
          .map(async (row) => {
            const diff = await api.GET("/workspaces/{workspace_id}/harness/diff", {
              params: {
                path: { workspace_id: workspaceId },
                query: { from_version: row.parent_version as number, to_version: row.version },
              },
              headers,
            });
            return [row.version, diff.data?.changes ?? []] as const;
          }),
      );
      setVersions(versionsRes.data);
      setDiffs(new Map(diffEntries));
      setRuns(runsRes.data);
      setWeaknesses(weaknessRes.data);
      setProposals(proposalsRes.data);
      setReports(reportsRes.data);
      setError(null);
    } catch {
      setError("API unreachable — is `make dev` running?");
    }
  }, [getHeaders, workspaceId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // Live-ish: while a loop run is in flight, poll — a promotion may tick the clock.
  const hasActiveRun = runs.some((run) => ACTIVE_STATUSES.has(run.status));
  useEffect(() => {
    if (!hasActiveRun) return;
    const timer = setInterval(() => void refresh(), 4000);
    return () => clearInterval(timer);
  }, [hasActiveRun, refresh]);

  if (error) {
    return <p className="text-destructive text-sm">{error}</p>;
  }
  if (versions === null) {
    return <p className="text-muted-foreground text-sm">Loading…</p>;
  }

  const ticks = versions.map((row) => joinTick(row, diffs, runs, proposals, weaknesses));
  const activeVersion = versions.find((row) => row.active)?.version ?? 1;
  const promotions = versions.length - 1;
  const queued = proposals.filter((proposal) => proposal.status === "pending_review");
  const series = scoreSeries(reports);
  const cells = heatmapCells(weaknesses, proposals, runs);
  const zero = promotions === 0 && runs.length === 0;
  const stasis = !zero && isStasis(runs);

  return (
    <>
      <Card className="w-full max-w-3xl">
        <CardHeader>
          <CardTitle className="flex items-baseline gap-3 text-lg">
            <span className="font-mono text-3xl" data-testid="evolution-clock">
              v{activeVersion}
            </span>
            <span className="text-muted-foreground text-sm font-normal">
              {promotions === 0
                ? "no validated improvements yet"
                : `${promotions} validated improvement${promotions === 1 ? "" : "s"}`}
              {hasActiveRun && " · loop running…"}
            </span>
          </CardTitle>
          <CardDescription>
            Time on this page is measured in promotions, not dates. When nothing improves, time
            visibly stands still.
          </CardDescription>
        </CardHeader>
      </Card>

      {queued.length > 0 && (
        <Card className="w-full max-w-3xl border-violet-200 bg-violet-50/50">
          <CardContent className="flex items-center gap-3 pt-6">
            <p className="flex-1 text-sm">
              <span className="font-medium">
                {queued.length} proposal{queued.length === 1 ? "" : "s"} awaiting human review
              </span>{" "}
              — arena-validated, parked by the sealed gate&apos;s tier policy.
            </p>
            <Link
              href={`/workspaces/${workspaceId}/loop#review-queue`}
              className="hover:bg-accent inline-flex h-9 items-center rounded-md border px-3 text-sm font-medium"
              data-testid="queue-link"
            >
              Review on the Loop page →
            </Link>
          </CardContent>
        </Card>
      )}

      {zero && <ZeroState workspaceId={workspaceId} />}
      {stasis && <StasisBanner workspaceId={workspaceId} />}

      <Card className="w-full max-w-3xl">
        <CardHeader>
          <CardTitle className="text-lg">Eval score across versions</CardTitle>
          <CardDescription>
            The sealed evaluator&apos;s overall score, latest report per version — the incumbent
            score at each tick of the clock.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <ScoreCurve series={series} />
        </CardContent>
      </Card>

      <Card className="w-full max-w-3xl">
        <CardHeader>
          <CardTitle className="text-lg">Evolution timeline</CardTitle>
          <CardDescription>
            Every tick is a version: what changed, why, and the arena evidence that let it land.
            Calendar dates are footnotes here.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <ul className="relative ml-1.5 border-l border-slate-200 pl-0">
            {ticks.map((tick) => (
              <TickCard
                key={tick.row.version}
                tick={tick}
                active={tick.row.version === activeVersion}
              />
            ))}
          </ul>
        </CardContent>
      </Card>

      <Card className="w-full max-w-3xl">
        <CardHeader>
          <CardTitle className="text-lg">Weakness patterns</CardTitle>
          <CardDescription>
            Mined weaknesses by kind and pipeline stage; cell intensity is the pattern&apos;s
            size in exemplars.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <WeaknessHeatmap cells={cells} />
        </CardContent>
      </Card>
    </>
  );
}

export default function EvolutionPage() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  return (
    <main className="flex min-h-screen flex-col items-center gap-4 p-8 pt-16">
      <div className="w-full max-w-3xl">
        <Link href="/workspaces" className="text-muted-foreground text-sm hover:underline">
          ← Workspaces
        </Link>
      </div>
      <RequireSignedIn>
        <EvolutionPanel workspaceId={workspaceId} />
      </RequireSignedIn>
    </main>
  );
}
