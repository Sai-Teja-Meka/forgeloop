import { clerkMiddleware } from "@clerk/nextjs/server";
import { NextResponse } from "next/server";

// Without a Clerk key (local dev-bypass mode, CI) the middleware is a no-op.
// NEXT_PUBLIC_ vars are inlined at build time, so this resolves statically.
export default process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY
  ? clerkMiddleware()
  : () => NextResponse.next();

export const config = {
  matcher: [
    // Skip Next.js internals and static files.
    "/((?!_next|[^?]*\\.(?:html?|css|js(?!on)|jpe?g|webp|png|gif|svg|ttf|woff2?|ico|csv|docx?|xlsx?|zip|webmanifest)).*)",
    "/(api|trpc)(.*)",
  ],
};
