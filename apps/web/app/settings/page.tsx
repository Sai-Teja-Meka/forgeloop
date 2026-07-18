"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { createApiClient, type components } from "@forgeloop/schemas";

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { RequireSignedIn, useApiAuth } from "@/lib/auth";

type Billing = components["schemas"]["BillingOut"];
type Workspace = components["schemas"]["WorkspaceOut"];

const api = createApiClient(
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000",
);

function SettingsPanel() {
  const { getHeaders } = useApiAuth();
  const [billing, setBilling] = useState<Billing | null>(null);
  const [workspaces, setWorkspaces] = useState<Workspace[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const headers = await getHeaders();
      const [billingRes, workspacesRes] = await Promise.all([
        api.GET("/billing", { headers }),
        api.GET("/workspaces", { headers }),
      ]);
      if (!billingRes.data || !workspacesRes.data) {
        setError("API error while loading settings");
        return;
      }
      setBilling(billingRes.data);
      setWorkspaces(workspacesRes.data);
      setError(null);
    } catch {
      setError("API unreachable — is `make dev` running?");
    }
  }, [getHeaders]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  return (
    <Card className="w-full max-w-3xl">
      <CardHeader>
        <CardTitle className="text-lg">Organization</CardTitle>
        <CardDescription>
          Identity comes from your sign-in provider; plan and seats from{" "}
          <Link href="/billing" className="underline underline-offset-4">
            Billing
          </Link>
          .
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {error && <p className="text-destructive text-sm">{error}</p>}
        {billing === null || workspaces === null ? (
          <p className="text-muted-foreground text-sm">Loading…</p>
        ) : (
          <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm sm:grid-cols-4">
            <dt className="text-muted-foreground">Plan</dt>
            <dd className="capitalize">
              {billing.plan.name} ({billing.status})
            </dd>
            <dt className="text-muted-foreground">Seats</dt>
            <dd>{billing.seats}</dd>
            <dt className="text-muted-foreground">Workspaces</dt>
            <dd>
              {workspaces.length}
              {billing.plan.max_workspaces !== null && ` / ${billing.plan.max_workspaces}`}
            </dd>
            <dt className="text-muted-foreground">Review workflow</dt>
            <dd>{billing.plan.review_proposals ? "enabled (Team)" : "Team plan only"}</dd>
          </dl>
        )}
        <p className="text-muted-foreground text-xs">
          Workspace API keys live on each workspace&apos;s{" "}
          <Link href="/workspaces" className="underline underline-offset-4">
            Keys page
          </Link>
          . Members and roles mirror your identity provider and are read-only here.
        </p>
      </CardContent>
    </Card>
  );
}

export default function SettingsPage() {
  return (
    <main className="flex min-h-screen flex-col items-center gap-4 p-8 pt-16">
      <RequireSignedIn>
        <SettingsPanel />
      </RequireSignedIn>
    </main>
  );
}
