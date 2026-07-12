import type { Metadata } from "next";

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
      <body className="antialiased">{children}</body>
    </html>
  );
}
