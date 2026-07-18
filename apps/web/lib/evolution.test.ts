import { describe, expect, it } from "vitest";

import {
  heatmapCells,
  isStasis,
  proposalIdFromComment,
  scoreSeries,
  versionAuthor,
  weaknessStage,
} from "./evolution";

const UUID = "123e4567-e89b-12d3-a456-426614174000";

describe("versionAuthor", () => {
  it("manual for user-created versions", () => {
    expect(versionAuthor({ version: 1, created_by: "user", comment: "seeded" })).toBe("manual");
  });
  it("human for human-approved loop proposals", () => {
    expect(
      versionAuthor({
        version: 3,
        created_by: "loop",
        comment: `human-approved loop proposal ${UUID}: add rule`,
      }),
    ).toBe("human");
  });
  it("loop for auto-promotions", () => {
    expect(
      versionAuthor({ version: 2, created_by: "loop", comment: "loop run abc: widen top_k" }),
    ).toBe("loop");
  });
});

describe("proposalIdFromComment", () => {
  it("extracts the uuid", () => {
    expect(proposalIdFromComment(`human-approved loop proposal ${UUID}: x`)).toBe(UUID);
  });
  it("null when absent", () => {
    expect(proposalIdFromComment("loop run 9: widen top_k")).toBeNull();
    expect(proposalIdFromComment(null)).toBeNull();
  });
});

describe("scoreSeries", () => {
  it("keeps the latest report per version, ascending by version", () => {
    const series = scoreSeries([
      { harness_version: 2, overall_score: 0.8, created_at: "2026-07-02" },
      { harness_version: 1, overall_score: 0.5, created_at: "2026-07-01" },
      { harness_version: 1, overall_score: 0.6, created_at: "2026-07-03" }, // later rerun wins
    ]);
    expect(series).toEqual([
      { version: 1, score: 0.6 },
      { version: 2, score: 0.8 },
    ]);
  });
});

describe("isStasis", () => {
  const rejected = { status: "rejected" };
  it("true when the last K settled runs had zero promotions", () => {
    expect(isStasis([rejected, rejected, rejected], 3)).toBe(true);
  });
  it("false with fewer than K settled runs", () => {
    expect(isStasis([rejected, rejected], 3)).toBe(false);
  });
  it("false when a recent run promoted", () => {
    expect(isStasis([rejected, { status: "promoted" }, rejected], 3)).toBe(false);
  });
  it("ignores in-flight runs and older promotions beyond K", () => {
    const runs = [
      { status: "running" },
      rejected,
      { status: "no_weakness" },
      { status: "aborted" },
      { status: "promoted" }, // 4th settled run — outside K=3
    ];
    expect(isStasis(runs, 3)).toBe(true);
  });
});

describe("weaknessStage / heatmapCells", () => {
  const report = { id: "w1", kind: "retrieval_miss", exemplars: [1, 2, 3] };
  it("mined when nothing references it", () => {
    expect(weaknessStage(report, [], [])).toBe("mined");
  });
  it("in-arena while a run is in flight", () => {
    expect(
      weaknessStage(report, [], [{ status: "running", weakness_report_id: "w1" }]),
    ).toBe("in-arena");
  });
  it("proposed while a proposal awaits a human", () => {
    expect(
      weaknessStage(report, [{ id: "p1", status: "pending_review", weakness_report_id: "w1" }], []),
    ).toBe("proposed");
  });
  it("terminal proposal statuses win", () => {
    expect(
      weaknessStage(report, [{ id: "p1", status: "promoted", weakness_report_id: "w1" }], []),
    ).toBe("promoted");
    expect(
      weaknessStage(report, [{ id: "p1", status: "rejected", weakness_report_id: "w1" }], []),
    ).toBe("rejected");
  });
  it("buckets by kind and stage, summing exemplar sizes", () => {
    const cells = heatmapCells(
      [
        report,
        { id: "w2", kind: "retrieval_miss", exemplars: [1] },
        { id: "w3", kind: "wrong_answer", exemplars: [1, 2] },
      ],
      [{ id: "p1", status: "promoted", weakness_report_id: "w1" }],
      [],
    );
    expect(cells).toContainEqual({
      kind: "retrieval_miss",
      stage: "promoted",
      reports: 1,
      exemplars: 3,
    });
    expect(cells).toContainEqual({
      kind: "retrieval_miss",
      stage: "mined",
      reports: 1,
      exemplars: 1,
    });
    expect(cells).toContainEqual({ kind: "wrong_answer", stage: "mined", reports: 1, exemplars: 2 });
  });
});
