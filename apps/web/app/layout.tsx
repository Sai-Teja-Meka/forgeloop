import type { Metadata } from "next";
import Link from "next/link";

import { AuthCorner, AuthProvider } from "@/lib/auth";

import "./globals.css";

export const metadata: Metadata = {
  title: "Forgeloop",
  description: "Every other RAG tool ships static. Forgeloop ships a gradient.",
};

// Deploy stamp, injected at build time (Vercel/Docker set these from git).
// Falls back to a readable placeholder in local dev.
const APP_VERSION = process.env.NEXT_PUBLIC_APP_VERSION ?? "0.1.0";
const GIT_SHA = (process.env.NEXT_PUBLIC_GIT_SHA ?? "dev").slice(0, 12);

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="flex min-h-screen flex-col antialiased">
        <AuthProvider>
          <header className="fixed inset-x-0 top-0 z-10 flex h-12 items-center gap-6 border-b bg-background/80 px-6 backdrop-blur">
            <Link href="/" className="text-sm font-semibold">
              Forgeloop
            </Link>
            <nav className="flex flex-1 gap-4 text-sm">
              <Link href="/" className="underline-offset-4 hover:underline">
                Status
              </Link>
              <Link
                href="/workspaces"
                className="underline-offset-4 hover:underline"
              >
                Workspaces
              </Link>
              <Link
                href="/billing"
                className="underline-offset-4 hover:underline"
              >
                Billing
              </Link>
              <Link
                href="/settings"
                className="underline-offset-4 hover:underline"
              >
                Settings
              </Link>
            </nav>
            <AuthCorner />
          </header>
          <div className="flex-1">{children}</div>
          <footer className="text-muted-foreground flex items-center justify-between border-t px-6 py-3 text-xs">
            <span>Forgeloop — every other RAG tool ships static; this one ships a gradient.</span>
            <span className="font-mono" title="build version · git sha">
              v{APP_VERSION} · {GIT_SHA}
            </span>
          </footer>
        </AuthProvider>
      </body>
    </html>
  );
}
