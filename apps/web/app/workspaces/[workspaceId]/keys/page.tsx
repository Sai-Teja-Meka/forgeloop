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

type ApiKey = components["schemas"]["ApiKeyOut"];

const api = createApiClient(
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000",
);

function KeysPanel({ workspaceId }: { workspaceId: string }) {
  const { getHeaders } = useApiAuth();
  const [keys, setKeys] = useState<ApiKey[] | null>(null);
  const [name, setName] = useState("");
  const [freshKey, setFreshKey] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const { data } = await api.GET("/workspaces/{workspace_id}/api-keys", {
        params: { path: { workspace_id: workspaceId } },
        headers: await getHeaders(),
      });
      if (data) {
        setKeys(data);
        setError(null);
      } else {
        setError("API error while loading keys");
      }
    } catch {
      setError("API unreachable — is `make dev` running?");
    }
  }, [getHeaders, workspaceId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const createKey = async () => {
    setBusy(true);
    try {
      const { data, response } = await api.POST("/workspaces/{workspace_id}/api-keys", {
        params: { path: { workspace_id: workspaceId } },
        headers: await getHeaders(),
        body: { name },
      });
      if (data) {
        setFreshKey(data.key);
        setName("");
        setError(null);
      } else {
        setError(`API returned ${response.status} while creating the key`);
      }
    } finally {
      setBusy(false);
      await refresh();
    }
  };

  const revoke = async (keyId: string) => {
    await api.DELETE("/workspaces/{workspace_id}/api-keys/{key_id}", {
      params: { path: { workspace_id: workspaceId, key_id: keyId } },
      headers: await getHeaders(),
    });
    await refresh();
  };

  return (
    <Card className="w-full max-w-3xl">
      <CardHeader>
        <CardTitle className="text-lg">API keys</CardTitle>
        <CardDescription>
          Programmatic access to this workspace&apos;s <code>/query</code> and{" "}
          <code>/traces/ingest</code> — nothing else. Send as{" "}
          <code>X-Api-Key</code> or <code>Authorization: Bearer</code>. Secrets are hashed
          at rest and shown exactly once.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {error && <p className="text-destructive text-sm">{error}</p>}
        {freshKey && (
          <div className="rounded border border-emerald-200 bg-emerald-50/60 p-2 text-sm">
            <p className="mb-1 font-medium">Copy this key now — it will not be shown again:</p>
            <code className="block break-all font-mono text-xs">{freshKey}</code>
            <Button
              variant="ghost"
              className="mt-1 h-7 px-2 text-xs"
              onClick={() => setFreshKey(null)}
            >
              I stored it
            </Button>
          </div>
        )}
        <div className="flex gap-2">
          <Input
            placeholder="Key name (e.g. ci-bot, agent-bridge)"
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
          <Button disabled={busy || name.trim() === ""} onClick={createKey}>
            Create key
          </Button>
        </div>
        {keys === null ? (
          <p className="text-muted-foreground text-sm">Loading…</p>
        ) : keys.length === 0 ? (
          <p className="text-muted-foreground text-sm">No keys yet.</p>
        ) : (
          <ul>
            {keys.map((key) => (
              <li
                key={key.id}
                className="flex items-center gap-3 border-b px-1 py-2 last:border-b-0"
              >
                <div className="min-w-0 flex-1">
                  <p className="text-sm">
                    {key.name}{" "}
                    <span className="text-muted-foreground font-mono text-xs">
                      {key.prefix}…
                    </span>
                  </p>
                  <p className="text-muted-foreground text-xs">
                    created {new Date(key.created_at).toLocaleDateString()}
                    {key.revoked_at &&
                      ` · revoked ${new Date(key.revoked_at).toLocaleDateString()}`}
                  </p>
                </div>
                {key.revoked_at === null ? (
                  <Button
                    variant="outline"
                    className="h-8 px-2 text-xs"
                    onClick={() => revoke(key.id)}
                  >
                    Revoke
                  </Button>
                ) : (
                  <span className="rounded bg-red-100 px-1.5 py-0.5 font-mono text-xs text-red-800">
                    revoked
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

export default function KeysPage() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  return (
    <main className="flex min-h-screen flex-col items-center gap-4 p-8 pt-16">
      <div className="w-full max-w-3xl">
        <Link href="/workspaces" className="text-muted-foreground text-sm hover:underline">
          ← Workspaces
        </Link>
      </div>
      <RequireSignedIn>
        <KeysPanel workspaceId={workspaceId} />
      </RequireSignedIn>
    </main>
  );
}
