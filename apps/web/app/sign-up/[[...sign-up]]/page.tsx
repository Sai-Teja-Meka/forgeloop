"use client";

import { SignUp } from "@clerk/nextjs";

import { clerkEnabled } from "@/lib/auth";

export default function SignUpPage() {
  return (
    <main className="flex min-h-screen items-center justify-center p-8">
      {clerkEnabled ? (
        <SignUp />
      ) : (
        <p className="text-muted-foreground max-w-md text-sm">
          Clerk is not configured (no NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY), so
          the app is running in dev auth bypass — you are already signed in as
          the local dev user.
        </p>
      )}
    </main>
  );
}
