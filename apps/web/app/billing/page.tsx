"use client";

import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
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

type Billing = components["schemas"]["BillingOut"];
type Plan = components["schemas"]["PlanOut"];

const api = createApiClient(
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000",
);

function UsageBar({
  label,
  used,
  limit,
}: {
  label: string;
  used: number;
  limit: number | null;
}) {
  const fraction = limit === null ? 0 : Math.min(1, used / Math.max(1, limit));
  const nearCap = limit !== null && fraction >= 0.8;
  return (
    <div className="space-y-1">
      <div className="flex items-baseline justify-between text-sm">
        <span>{label}</span>
        <span className="text-muted-foreground font-mono text-xs">
          {used}
          {limit !== null ? ` / ${limit}` : " · metered"}
        </span>
      </div>
      <div className="bg-muted h-2 w-full overflow-hidden rounded">
        <div
          className={`h-2 rounded ${nearCap ? "bg-amber-500" : "bg-[#2a78d6]"}`}
          style={{ width: limit === null ? "4px" : `${Math.max(2, fraction * 100)}%` }}
        />
      </div>
    </div>
  );
}

function PlanCard({
  plan,
  current,
  onUpgrade,
  busy,
}: {
  plan: Plan;
  current: boolean;
  onUpgrade: (name: "pro" | "team") => void;
  busy: boolean;
}) {
  const lines =
    plan.name === "free"
      ? ["1 workspace", "Capped traces per month", "Weekly scheduled loop"]
      : plan.name === "pro"
        ? ["Unlimited workspaces", "Metered traces", "On-demand loop runs"]
        : [
            `${plan.included_seats} seats included`,
            "Everything in Pro",
            "Human-gate review workflow",
          ];
  return (
    <div className={`flex-1 rounded border p-3 ${current ? "border-[#2a78d6]" : ""}`}>
      <p className="flex items-center justify-between text-sm font-semibold capitalize">
        {plan.name}
        {current && (
          <span className="rounded bg-blue-100 px-1.5 py-0.5 font-mono text-xs text-blue-800">
            current
          </span>
        )}
      </p>
      <ul className="text-muted-foreground mt-2 space-y-1 text-xs">
        {lines.map((line) => (
          <li key={line}>· {line}</li>
        ))}
      </ul>
      {!current && plan.name !== "free" && (
        <Button
          className="mt-3 h-8 w-full text-xs"
          disabled={busy}
          onClick={() => onUpgrade(plan.name as "pro" | "team")}
        >
          Upgrade to {plan.name}
        </Button>
      )}
    </div>
  );
}

function BillingPanel() {
  const { getHeaders } = useApiAuth();
  const searchParams = useSearchParams();
  const [billing, setBilling] = useState<Billing | null>(null);
  const [plans, setPlans] = useState<Plan[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const checkoutState = searchParams.get("checkout");

  const refresh = useCallback(async () => {
    try {
      const headers = await getHeaders();
      const [billingRes, plansRes] = await Promise.all([
        api.GET("/billing", { headers }),
        api.GET("/billing/plans", { headers }),
      ]);
      if (!billingRes.data || !plansRes.data) {
        setError("API error while loading billing");
        return;
      }
      setBilling(billingRes.data);
      setPlans(plansRes.data);
      setError(null);
    } catch {
      setError("API unreachable — is `make dev` running?");
    }
  }, [getHeaders]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const upgrade = async (plan: "pro" | "team") => {
    setBusy(true);
    try {
      const { data, response } = await api.POST("/billing/checkout", {
        headers: await getHeaders(),
        body: { plan },
      });
      if (data) {
        window.location.href = data.url; // Stripe Checkout takes over
      } else {
        setError(
          response.status === 503
            ? "Stripe is not configured on this server (set FORGELOOP_STRIPE_* env)."
            : `API returned ${response.status} while starting checkout`,
        );
      }
    } finally {
      setBusy(false);
    }
  };

  const openPortal = async () => {
    const { data, response } = await api.POST("/billing/portal", {
      headers: await getHeaders(),
    });
    if (data) {
      window.location.href = data.url;
    } else {
      setError(
        response.status === 409
          ? "No billing account yet — upgrade first."
          : `API returned ${response.status} while opening the portal`,
      );
    }
  };

  return (
    <>
      <Card className="w-full max-w-3xl">
        <CardHeader>
          <CardTitle className="text-lg">Plan &amp; usage</CardTitle>
          <CardDescription>
            Usage counters reset at your billing period boundary — the calendar month on
            free, your Stripe period once subscribed.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {checkoutState === "success" && (
            <p className="rounded bg-emerald-50 px-2 py-1 text-sm text-emerald-800">
              Checkout complete — your plan updates as soon as Stripe&apos;s webhook lands.
            </p>
          )}
          {error && <p className="text-destructive text-sm">{error}</p>}
          {billing === null ? (
            <p className="text-muted-foreground text-sm">Loading…</p>
          ) : (
            <>
              <p className="text-sm">
                <span className="font-semibold capitalize">{billing.plan.name}</span>
                {" · "}
                <span className="text-muted-foreground">
                  {billing.status} · {billing.seats} seat(s) · period started{" "}
                  {new Date(billing.period_start).toLocaleDateString()}
                </span>
              </p>
              <UsageBar
                label="Traces this period"
                used={billing.usage.traces.used}
                limit={billing.usage.traces.limit}
              />
              <UsageBar
                label="Loop runs this period"
                used={billing.usage.loop_runs.used}
                limit={billing.usage.loop_runs.limit}
              />
              {billing.has_stripe_customer && (
                <Button variant="outline" className="h-8 text-xs" onClick={openPortal}>
                  Manage subscription (Stripe portal)
                </Button>
              )}
            </>
          )}
        </CardContent>
      </Card>

      <Card className="w-full max-w-3xl">
        <CardHeader>
          <CardTitle className="text-lg">Plans</CardTitle>
          <CardDescription>
            Free tastes the loop. Pro buys the loop. Team buys governance — the sealed
            gate&apos;s human-review tier.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {plans === null || billing === null ? (
            <p className="text-muted-foreground text-sm">Loading…</p>
          ) : (
            <div className="flex flex-col gap-3 sm:flex-row">
              {plans.map((plan) => (
                <PlanCard
                  key={plan.name}
                  plan={plan}
                  current={plan.name === billing.plan.name}
                  onUpgrade={upgrade}
                  busy={busy}
                />
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </>
  );
}

export default function BillingPage() {
  return (
    <main className="flex min-h-screen flex-col items-center gap-4 p-8 pt-16">
      <RequireSignedIn>
        <Suspense>
          <BillingPanel />
        </Suspense>
      </RequireSignedIn>
    </main>
  );
}
