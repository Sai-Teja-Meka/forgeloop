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

type TraceSummary = components["schemas"]["TraceSummaryOut"];
type TraceDetail = components["schemas"]["TraceDetailOut"];
type Rating = components["schemas"]["FeedbackOut"]["rating"];

const api = createApiClient(
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000",
);

interface Filters {
  rating: Rating | "";
  harnessVersion: string;
  since: string;
  until: string;
}

const NO_FILTERS: Filters = { rating: "", harnessVersion: "", since: "", until: "" };

function FilterBar({
  filters,
  onChange,
}: {
  filters: Filters;
  onChange: (filters: Filters) => void;
}) {
  const selectClass =
    "border-input bg-background h-9 rounded-md border px-2 text-sm";
  return (
    <div className="mb-4 flex flex-wrap items-end gap-3">
      <label className="flex flex-col gap-1 text-xs font-medium">
        Rating
        <select
          className={selectClass}
          value={filters.rating}
          onChange={(e) =>
            onChange({ ...filters, rating: e.target.value as Filters["rating"] })
          }
        >
          <option value="">any</option>
          <option value="up">up</option>
          <option value="down">down</option>
        </select>
      </label>
      <label className="flex flex-col gap-1 text-xs font-medium">
        Harness version
        <Input
          type="number"
          min={1}
          className="h-9 w-28"
          value={filters.harnessVersion}
          onChange={(e) => onChange({ ...filters, harnessVersion: e.target.value })}
          placeholder="any"
        />
      </label>
      <label className="flex flex-col gap-1 text-xs font-medium">
        From
        <Input
          type="date"
          className="h-9 w-40"
          value={filters.since}
          onChange={(e) => onChange({ ...filters, since: e.target.value })}
        />
      </label>
      <label className="flex flex-col gap-1 text-xs font-medium">
        To
        <Input
          type="date"
          className="h-9 w-40"
          value={filters.until}
          onChange={(e) => onChange({ ...filters, until: e.target.value })}
        />
      </label>
      <Button variant="ghost" onClick={() => onChange(NO_FILTERS)}>
        Clear
      </Button>
    </div>
  );
}

function RatingBadges({ ratings }: { ratings: TraceSummary["ratings"] }) {
  const up = ratings.up ?? 0;
  const down = ratings.down ?? 0;
  if (up === 0 && down === 0) {
    return <span className="text-muted-foreground text-xs">—</span>;
  }
  return (
    <span className="text-xs">
      {up > 0 && <span className="mr-1 text-emerald-600">▲{up}</span>}
      {down > 0 && <span className="text-red-600">▼{down}</span>}
    </span>
  );
}

function TraceRow({
  trace,
  onOpen,
}: {
  trace: TraceSummary;
  onOpen: (id: string) => void;
}) {
  return (
    <li>
      <button
        className="hover:bg-accent flex w-full items-center gap-3 border-b px-1 py-2 text-left last:border-b-0"
        onClick={() => onOpen(trace.id)}
      >
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm">{trace.raw_query}</p>
          <p className="text-muted-foreground text-xs">
            {new Date(trace.created_at).toLocaleString()} · v
            {trace.harness_version} · {trace.provider}/{trace.model} ·{" "}
            {trace.latency_ms} ms · ${trace.cost_usd.toFixed(4)}
          </p>
        </div>
        <RatingBadges ratings={trace.ratings} />
      </button>
    </li>
  );
}

function DetailField({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <p className="text-muted-foreground text-xs font-medium uppercase">{label}</p>
      <div className="text-sm whitespace-pre-wrap">{children}</div>
    </div>
  );
}

function TraceDrawer({
  detail,
  onClose,
}: {
  detail: TraceDetail | null;
  onClose: () => void;
}) {
  if (!detail) return null;
  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <button
        aria-label="Close trace detail"
        className="flex-1 bg-black/30"
        onClick={onClose}
      />
      <div className="bg-background h-full w-full max-w-xl space-y-4 overflow-y-auto border-l p-6 shadow-xl">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold">Trace</h2>
          <Button variant="ghost" onClick={onClose}>
            Close
          </Button>
        </div>
        <p className="text-muted-foreground text-xs">
          {new Date(detail.created_at).toLocaleString()} · harness v
          {detail.harness_version} · mode {detail.mode}
        </p>
        <DetailField label="Raw query">{detail.raw_query}</DetailField>
        <DetailField label="Rewritten query">{detail.rewritten_query}</DetailField>
        <DetailField label="Answer">{detail.answer}</DetailField>
        <DetailField label="Citations">
          {detail.citations.length === 0
            ? "—"
            : detail.citations.map((c, i) => (
                <p key={i} className="font-mono text-xs">
                  [{String(c.marker)}] chunk {String(c.chunk_id)} — “
                  {String(c.claim)}”
                </p>
              ))}
        </DetailField>
        <DetailField label="Retrieved (ids + scores)">
          {detail.retrieved.map((r, i) => (
            <p key={i} className="font-mono text-xs">
              {String(r.chunk_id)} · {Number(r.score).toFixed(4)}
            </p>
          ))}
        </DetailField>
        <DetailField label="Generation">
          {detail.provider}/{detail.model} · {detail.tokens_in}→
          {detail.tokens_out} tokens · ${detail.cost_usd.toFixed(6)} ·{" "}
          {detail.latency_ms} ms
        </DetailField>
        <DetailField label="Prompt hash">
          <span className="font-mono text-xs">{detail.prompt_hash}</span>
        </DetailField>
        <DetailField label="Feedback">
          {detail.feedback.length === 0
            ? "none yet"
            : detail.feedback.map((f) => (
                <p key={f.user_id} className="text-xs">
                  {f.rating === "up" ? "▲" : "▼"} {f.user_id}
                  {f.correction && ` — “${f.correction}”`}
                  {f.missed_source && ` (missed: ${f.missed_source})`}
                </p>
              ))}
        </DetailField>
      </div>
    </div>
  );
}

function TracesPanel({ workspaceId }: { workspaceId: string }) {
  const { getHeaders } = useApiAuth();
  const [traces, setTraces] = useState<TraceSummary[] | null>(null);
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [detail, setDetail] = useState<TraceDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const query: Record<string, string | number> = {};
      if (filters.rating) query.rating = filters.rating;
      if (filters.harnessVersion) query.harness_version = Number(filters.harnessVersion);
      if (filters.since) query.since = `${filters.since}T00:00:00Z`;
      if (filters.until) query.until = `${filters.until}T23:59:59Z`;
      const { data, response } = await api.GET(
        "/workspaces/{workspace_id}/traces",
        {
          params: { path: { workspace_id: workspaceId }, query },
          headers: await getHeaders(),
        },
      );
      if (!data) {
        setError(`API returned ${response.status} while listing traces`);
        return;
      }
      setTraces(data);
      setError(null);
    } catch {
      setError("API unreachable — is `make dev` running?");
    }
  }, [filters, getHeaders, workspaceId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const open = async (traceId: string) => {
    const { data } = await api.GET(
      "/workspaces/{workspace_id}/traces/{trace_id}",
      {
        params: { path: { workspace_id: workspaceId, trace_id: traceId } },
        headers: await getHeaders(),
      },
    );
    if (data) setDetail(data);
  };

  return (
    <Card className="w-full max-w-3xl">
      <CardHeader>
        <CardTitle className="text-lg">Traces</CardTitle>
        <CardDescription>
          Every query&apos;s replayable record — the fuel for the
          self-improvement loop. Click a row for the full pipeline record.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <FilterBar filters={filters} onChange={setFilters} />
        {error ? (
          <p className="text-destructive text-sm">{error}</p>
        ) : traces === null ? (
          <p className="text-muted-foreground text-sm">Loading…</p>
        ) : traces.length === 0 ? (
          <p className="text-muted-foreground text-sm">
            No traces match — run a query in this workspace first.
          </p>
        ) : (
          <ul>
            {traces.map((t) => (
              <TraceRow key={t.id} trace={t} onOpen={open} />
            ))}
          </ul>
        )}
      </CardContent>
      <TraceDrawer detail={detail} onClose={() => setDetail(null)} />
    </Card>
  );
}

export default function TracesPage() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  return (
    <main className="flex min-h-screen flex-col items-center gap-4 p-8 pt-16">
      <div className="w-full max-w-3xl">
        <Link
          href="/workspaces"
          className="text-muted-foreground text-sm hover:underline"
        >
          ← Workspaces
        </Link>
      </div>
      <RequireSignedIn>
        <TracesPanel workspaceId={workspaceId} />
      </RequireSignedIn>
    </main>
  );
}
