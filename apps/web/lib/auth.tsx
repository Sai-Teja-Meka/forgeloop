"use client";

/**
 * Auth abstraction. With NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY set, everything is
 * Clerk: provider, sign-in/up, session JWTs on API calls. Without it (local
 * dev and CI), the app runs in dev-bypass mode against an API started with
 * FORGELOOP_DEV_AUTH_BYPASS=1 — no keys, no network, same code paths.
 *
 * Components must not talk to Clerk directly; they consume useApiAuth() and
 * the AuthProvider/AuthCorner/RequireSignedIn wrappers below, which are the
 * only Clerk-aware seams.
 */

import { createContext, useContext, useMemo } from "react";
import Link from "next/link";
import {
  ClerkProvider,
  SignInButton,
  UserButton,
  useAuth as useClerkAuth,
} from "@clerk/nextjs";

export const clerkEnabled = Boolean(
  process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY,
);

export interface ApiAuth {
  /** True once the caller may hit authenticated API routes. */
  signedIn: boolean;
  /** Still resolving the session (Clerk only). */
  loading: boolean;
  /** Headers to attach to every API request. */
  getHeaders: () => Promise<Record<string, string>>;
}

const ApiAuthContext = createContext<ApiAuth | null>(null);

export function useApiAuth(): ApiAuth {
  const auth = useContext(ApiAuthContext);
  if (!auth) throw new Error("useApiAuth must be used within <AuthProvider>");
  return auth;
}

function ClerkApiAuthBridge({ children }: { children: React.ReactNode }) {
  const { getToken, isSignedIn, isLoaded } = useClerkAuth();
  const value = useMemo<ApiAuth>(
    () => ({
      signedIn: Boolean(isSignedIn),
      loading: !isLoaded,
      getHeaders: async (): Promise<Record<string, string>> => {
        const token = await getToken();
        if (!token) return {};
        return { Authorization: `Bearer ${token}` };
      },
    }),
    [getToken, isSignedIn, isLoaded],
  );
  return (
    <ApiAuthContext.Provider value={value}>{children}</ApiAuthContext.Provider>
  );
}

function DevApiAuthProvider({ children }: { children: React.ReactNode }) {
  const value = useMemo<ApiAuth>(
    () => ({
      signedIn: true,
      loading: false,
      // The API's bypass injects its default dev identity; no headers needed.
      getHeaders: async () => ({}),
    }),
    [],
  );
  return (
    <ApiAuthContext.Provider value={value}>{children}</ApiAuthContext.Provider>
  );
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  if (clerkEnabled) {
    return (
      <ClerkProvider>
        <ClerkApiAuthBridge>{children}</ClerkApiAuthBridge>
      </ClerkProvider>
    );
  }
  return <DevApiAuthProvider>{children}</DevApiAuthProvider>;
}

/** Header widget: user button (Clerk) or a dev-bypass badge. */
export function AuthCorner() {
  const { signedIn, loading } = useApiAuth();
  if (!clerkEnabled) {
    return (
      <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-xs font-medium text-amber-800 dark:bg-amber-950 dark:text-amber-300">
        dev auth bypass
      </span>
    );
  }
  if (loading) return null;
  if (signedIn) return <UserButton />;
  return (
    <SignInButton mode="modal">
      <button className="text-sm font-medium underline-offset-4 hover:underline">
        Sign in
      </button>
    </SignInButton>
  );
}

/** Gate for pages that need an authenticated caller. */
export function RequireSignedIn({ children }: { children: React.ReactNode }) {
  const { signedIn, loading } = useApiAuth();
  if (loading) {
    return <p className="text-muted-foreground text-sm">Loading session…</p>;
  }
  if (!signedIn) {
    return (
      <p className="text-muted-foreground text-sm">
        You need to{" "}
        <Link href="/sign-in" className="underline underline-offset-4">
          sign in
        </Link>{" "}
        to manage workspaces.
      </p>
    );
  }
  return <>{children}</>;
}
