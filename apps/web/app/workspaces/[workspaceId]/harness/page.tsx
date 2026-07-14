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
import { activateLabel, formatHarnessValue } from "@/lib/harness";

type VersionSummary = components["schemas"]["HarnessVersionOut"];
type VersionDetail = components["schemas"]["HarnessVersionDetailOut"];
type Diff = components["schemas"]["HarnessDiffOut"];

const api = createApiClient(
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000",
);

function ConfigSection({ name, section }: { name: string; section: object }) {
  return (
    <div>
      <h3 className="mb-1 text-sm font-semibold capitalize">{name}</h3>
      <dl className="grid grid-cols-[10rem_1fr] gap-x-4 gap-y-1 border-l pl-3">
        {Object.entries(section).map(([key, value]) => (
          <div key={key} className="col-span-2 grid grid-cols-subgrid">
            <dt className="text-muted-foreground text-sm">{key}</dt>
            <dd className="text-sm whitespace-pre-wrap">
              {formatHarnessValue(value)}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function ActiveConfigCard({ detail }: { detail: VersionDetail }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-lg">
          Active harness — version {detail.version}
        </CardTitle>
        <CardDescription>
          {detail.comment ?? "no comment"} · by {detail.created_by} ·{" "}
          {new Date(detail.created_at).toLocaleString()}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {Object.entries(detail.harness).map(([name, section]) => (
          <ConfigSection key={name} name={name} section={section} />
        ))}
      </CardContent>
    </Card>
  );
}

function HistoryCard({
  versions,
  busy,
  onActivate,
}: {
  versions: VersionSummary[];
  busy: boolean;
  onActivate: (version: number) => Promise<void>;
}) {
  const active = versions.find((v) => v.active);
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-lg">History</CardTitle>
        <CardDescription>
          Versions are immutable — activating an older one is the rollback.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ul>
          {versions.map((v) => (
            <li
              key={v.version}
              className="flex items-center gap-3 border-b py-2 last:border-b-0"
            >
              <div className="flex-1">
                <p className="text-sm font-medium">
                  v{v.version}
                  {v.active && (
                    <span className="bg-primary text-primary-foreground ml-2 rounded px-1.5 py-0.5 text-xs">
                      active
                    </span>
                  )}
                </p>
                <p className="text-muted-foreground text-xs">
                  {v.comment ?? "no comment"} · by {v.created_by}
                  {v.parent_version != null && ` · from v${v.parent_version}`}
                  {" · "}
                  {new Date(v.created_at).toLocaleString()}
                </p>
              </div>
              {!v.active && (
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={() => void onActivate(v.version)}
                >
                  {activateLabel(v.version, active?.version ?? 0)}
                </Button>
              )}
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

function VersionSelect({
  label,
  value,
  versions,
  onChange,
}: {
  label: string;
  value: number;
  versions: VersionSummary[];
  onChange: (version: number) => void;
}) {
  return (
    <label className="flex items-center gap-2 text-sm">
      {label}
      <select
        className="border-input bg-background rounded-md border px-2 py-1"
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
      >
        {versions.map((v) => (
          <option key={v.version} value={v.version}>
            v{v.version}
          </option>
        ))}
      </select>
    </label>
  );
}

function DiffCard({
  versions,
  diff,
  fromVersion,
  toVersion,
  onSelect,
}: {
  versions: VersionSummary[];
  diff: Diff | null;
  fromVersion: number;
  toVersion: number;
  onSelect: (fromVersion: number, toVersion: number) => void;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-lg">Diff</CardTitle>
        <CardDescription>
          Key-level changes between two versions, side by side.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div className="mb-3 flex gap-4">
          <VersionSelect
            label="From"
            value={fromVersion}
            versions={versions}
            onChange={(v) => onSelect(v, toVersion)}
          />
          <VersionSelect
            label="To"
            value={toVersion}
            versions={versions}
            onChange={(v) => onSelect(fromVersion, v)}
          />
        </div>
        {diff === null ? (
          <p className="text-muted-foreground text-sm">Loading diff…</p>
        ) : diff.changes.length === 0 ? (
          <p className="text-muted-foreground text-sm">
            v{diff.from_version} and v{diff.to_version} are identical.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-muted-foreground border-b text-left">
                  <th className="py-1 pr-4 font-medium">key</th>
                  <th className="py-1 pr-4 font-medium">
                    v{diff.from_version}
                  </th>
                  <th className="py-1 font-medium">v{diff.to_version}</th>
                </tr>
              </thead>
              <tbody>
                {diff.changes.map((change) => (
                  <tr key={change.key} className="border-b align-top last:border-b-0">
                    <td className="py-1.5 pr-4 font-mono text-xs">
                      {change.key}
                    </td>
                    <td className="py-1.5 pr-4 whitespace-pre-wrap">
                      {change.op === "added"
                        ? "—"
                        : formatHarnessValue(change.from_value)}
                    </td>
                    <td className="py-1.5 whitespace-pre-wrap">
                      {change.op === "removed"
                        ? "—"
                        : formatHarnessValue(change.to_value)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function HarnessPanel({ workspaceId }: { workspaceId: string }) {
  const { getHeaders } = useApiAuth();
  const [detail, setDetail] = useState<VersionDetail | null>(null);
  const [versions, setVersions] = useState<VersionSummary[] | null>(null);
  const [diff, setDiff] = useState<Diff | null>(null);
  const [diffPair, setDiffPair] = useState<[number, number] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const path = { workspace_id: workspaceId };

  const refresh = useCallback(async () => {
    try {
      const headers = await getHeaders();
      const [active, history] = await Promise.all([
        api.GET("/workspaces/{workspace_id}/harness", {
          params: { path: { workspace_id: workspaceId } },
          headers,
        }),
        api.GET("/workspaces/{workspace_id}/harness/versions", {
          params: { path: { workspace_id: workspaceId } },
          headers,
        }),
      ]);
      if (!active.data || !history.data) {
        setError(
          `API returned ${active.response.status}/${history.response.status} loading the harness`,
        );
        return;
      }
      setDetail(active.data);
      setVersions(history.data);
      setError(null);
      setDiffPair((pair) => {
        if (pair) return pair;
        if (history.data.length < 2) return null;
        return [history.data[1].version, history.data[0].version];
      });
    } catch {
      setError("API unreachable — is `make dev` running?");
    }
  }, [getHeaders, workspaceId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (!diffPair) return;
    const [fromVersion, toVersion] = diffPair;
    let stale = false;
    const load = async () => {
      setDiff(null);
      const { data } = await api.GET(
        "/workspaces/{workspace_id}/harness/diff",
        {
          params: {
            path: { workspace_id: workspaceId },
            query: { from_version: fromVersion, to_version: toVersion },
          },
          headers: await getHeaders(),
        },
      );
      if (!stale && data) setDiff(data);
    };
    void load();
    return () => {
      stale = true;
    };
  }, [diffPair, getHeaders, workspaceId]);

  const activate = async (version: number) => {
    setBusy(true);
    try {
      const { response } = await api.POST(
        "/workspaces/{workspace_id}/harness/activate",
        { params: { path }, headers: await getHeaders(), body: { version } },
      );
      if (!response.ok) {
        setError(`Activate failed with ${response.status}`);
        return;
      }
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  if (error) {
    return <p className="text-destructive text-sm">{error}</p>;
  }
  if (!detail || !versions) {
    return <p className="text-muted-foreground text-sm">Loading…</p>;
  }
  return (
    <div className="w-full max-w-3xl space-y-6">
      <ActiveConfigCard detail={detail} />
      <HistoryCard versions={versions} busy={busy} onActivate={activate} />
      {versions.length >= 2 && diffPair && (
        <DiffCard
          versions={versions}
          diff={diff}
          fromVersion={diffPair[0]}
          toVersion={diffPair[1]}
          onSelect={(fromVersion, toVersion) =>
            setDiffPair([fromVersion, toVersion])
          }
        />
      )}
    </div>
  );
}

export default function HarnessPage() {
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
        <HarnessPanel workspaceId={workspaceId} />
      </RequireSignedIn>
    </main>
  );
}
