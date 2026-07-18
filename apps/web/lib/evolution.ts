/**
 * Presentation helpers for the Evolution page. Pure functions over API rows —
 * no fetching, no domain decisions (those live behind the sealed gate); this
 * module only arranges what the API already said.
 */

/** Structural slices of the API rows these helpers read. */
export interface VersionRow {
  version: number;
  created_by: "user" | "loop";
  comment: string | null;
}

export interface RunRow {
  status: string;
  promoted_version?: number | null;
  proposal_id?: string | null;
  weakness_report_id?: string | null;
}

export interface ReportRow {
  harness_version: number;
  overall_score: number;
  created_at: string;
  evaluator_config_hash: string;
}

export interface WeaknessRow {
  id: string;
  kind: string;
  exemplars: unknown[];
}

export interface ProposalRow {
  id: string;
  status: string;
  weakness_report_id?: string | null;
}

/** Who landed a version: the loop by itself, a human approving the loop's
 * proposal, or a person editing the harness by hand. Derived from the ledger
 * row's provenance fields, nothing else. */
export type Author = "loop" | "human" | "manual";

export function versionAuthor(row: VersionRow): Author {
  if (row.created_by === "user") return "manual";
  return row.comment?.startsWith("human-approved") ? "human" : "loop";
}

/** The proposal id embedded in a human-approval comment, if any. */
export function proposalIdFromComment(comment: string | null): string | null {
  const match = comment?.match(
    /human-approved loop proposal ([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/,
  );
  return match ? match[1] : null;
}

export interface ScorePoint {
  version: number;
  score: number;
  /** evaluator_config_hash — the judge's fingerprint at that report. */
  hash: string;
}

/** Latest eval score per harness version, ascending by version — the curve.
 * "Latest" by created_at (reports arrive newest-first or not; we sort). */
export function scoreSeries(reports: ReportRow[]): ScorePoint[] {
  const latest = new Map<number, ReportRow>();
  for (const report of reports) {
    const current = latest.get(report.harness_version);
    if (!current || report.created_at > current.created_at) {
      latest.set(report.harness_version, report);
    }
  }
  return [...latest.entries()]
    .sort(([a], [b]) => a - b)
    .map(([version, report]) => ({
      version,
      score: report.overall_score,
      hash: report.evaluator_config_hash,
    }));
}

export interface EvaluatorSegments {
  /** One row per version; each score sits under its segment's key, so the
   * chart never draws a stroke across an evaluator change. */
  data: Record<string, number | string>[];
  segmentKeys: string[];
  /** Version labels where a NEW evaluator begins — comparability breaks. */
  breaks: string[];
}

/** Split the curve wherever evaluator_config_hash changes between successive
 * points. The kernel forbids comparing scores from different judges
 * (assert_comparable); the dashboard must not draw a line that implies it. */
export function segmentByEvaluator(points: ScorePoint[]): EvaluatorSegments {
  const data: Record<string, number | string>[] = [];
  const segmentKeys: string[] = [];
  const breaks: string[] = [];
  let previousHash: string | null = null;
  let segment = -1;
  for (const point of points) {
    if (point.hash !== previousHash) {
      segment += 1;
      segmentKeys.push(`s${segment}`);
      if (previousHash !== null) breaks.push(`v${point.version}`);
      previousHash = point.hash;
    }
    data.push({
      label: `v${point.version}`,
      hash: point.hash,
      [`s${segment}`]: point.score,
    });
  }
  return { data, segmentKeys, breaks };
}

/** How many recent runs with no promotion before we call it stasis. */
export const STASIS_RUN_COUNT = 3;

/** Time stands still when the last K completed runs produced zero promotions.
 * Runs must be newest-first (the API's order); in-flight runs don't count —
 * they haven't failed to improve anything yet. */
export function isStasis(runs: RunRow[], k: number = STASIS_RUN_COUNT): boolean {
  const settled = runs.filter(
    (run) => run.status !== "pending" && run.status !== "running",
  );
  if (settled.length < k) return false;
  return settled.slice(0, k).every((run) => run.status !== "promoted");
}

/** The weakness pipeline stages the heatmap columns render, in order. */
export const WEAKNESS_STAGES = [
  "mined",
  "proposed",
  "in-arena",
  "promoted",
  "rejected",
] as const;

export type WeaknessStage = (typeof WEAKNESS_STAGES)[number];

/** Where one weakness report sits in the pipeline. A report can only move
 * forward through the proposal the loop cut from it. */
export function weaknessStage(
  report: WeaknessRow,
  proposals: ProposalRow[],
  runs: RunRow[],
): WeaknessStage {
  const active = runs.some(
    (run) =>
      run.weakness_report_id === report.id &&
      (run.status === "pending" || run.status === "running"),
  );
  const proposal = proposals.find((p) => p.weakness_report_id === report.id);
  if (proposal?.status === "promoted") return "promoted";
  if (proposal?.status === "rejected") return "rejected";
  if (active || proposal?.status === "proposed") return "in-arena";
  if (proposal?.status === "pending_review") return "proposed";
  return "mined";
}

export interface HeatmapCell {
  kind: string;
  stage: WeaknessStage;
  reports: number;
  exemplars: number;
}

/** kind × stage buckets; cell magnitude is the exemplar count (the weakness's
 * size), which the heatmap encodes as fill and prints as the label. */
export function heatmapCells(
  reports: WeaknessRow[],
  proposals: ProposalRow[],
  runs: RunRow[],
): HeatmapCell[] {
  const buckets = new Map<string, HeatmapCell>();
  for (const report of reports) {
    const stage = weaknessStage(report, proposals, runs);
    const key = `${report.kind}\0${stage}`;
    const cell = buckets.get(key) ?? {
      kind: report.kind,
      stage,
      reports: 0,
      exemplars: 0,
    };
    cell.reports += 1;
    cell.exemplars += report.exemplars.length;
    buckets.set(key, cell);
  }
  return [...buckets.values()];
}
