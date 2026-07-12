"use client";

import { useCallback, useEffect, useState } from "react";
import { createApiClient, type components } from "@forgeloop/schemas";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { cn } from "@/lib/utils";

type Healthz = components["schemas"]["HealthzResponse"];

const api = createApiClient(
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000",
);

function StatusPill({ ok, children }: { ok: boolean; children: React.ReactNode }) {
  return (
    <span
      className={cn(
        "rounded-full px-2.5 py-0.5 text-xs font-medium",
        ok
          ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
          : "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300",
      )}
    >
      {children}
    </span>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between border-b py-2.5 last:border-b-0">
      <span className="text-muted-foreground text-sm">{label}</span>
      {children}
    </div>
  );
}

export default function Home() {
  const [health, setHealth] = useState<Healthz | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const { data } = await api.GET("/healthz");
      if (!data) {
        setError("API responded without a payload");
        return;
      }
      setHealth(data);
      setError(null);
    } catch {
      setHealth(null);
      setError("API unreachable — is `make dev` running?");
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = setInterval(() => void refresh(), 5000);
    return () => clearInterval(timer);
  }, [refresh]);

  return (
    <main className="flex min-h-screen items-center justify-center p-8">
      <Card className="w-full max-w-md">
        <CardHeader>
          <CardTitle className="text-lg">Forgeloop</CardTitle>
          <CardDescription>
            Live from <code className="font-mono">GET /healthz</code> via the
            generated typed client. Refreshes every 5s.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {error ? (
            <p className="text-destructive text-sm">{error}</p>
          ) : health ? (
            <div>
              <Row label="status">
                <StatusPill ok={health.status === "ok"}>{health.status}</StatusPill>
              </Row>
              <Row label="version">
                <span className="font-mono text-sm">{health.version}</span>
              </Row>
              <Row label="db">
                <StatusPill ok={health.db === "ok"}>{health.db}</StatusPill>
              </Row>
              <Row label="redis">
                <StatusPill ok={health.redis === "ok"}>{health.redis}</StatusPill>
              </Row>
            </div>
          ) : (
            <p className="text-muted-foreground text-sm">Loading…</p>
          )}
        </CardContent>
      </Card>
    </main>
  );
}
