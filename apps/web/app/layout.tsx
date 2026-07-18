import type { Metadata } from "next";
import Link from "next/link";

import { AuthCorner, AuthProvider } from "@/lib/auth";

import "./globals.css";

export const metadata: Metadata = {
  title: "Forgeloop",
  description: "Every other RAG tool ships static. Forgeloop ships a gradient.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="antialiased">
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
          {children}
        </AuthProvider>
      </body>
    </html>
  );
}
