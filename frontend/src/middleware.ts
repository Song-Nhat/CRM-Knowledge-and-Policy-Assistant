import { NextRequest, NextResponse } from "next/server";

function generateNonce(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return btoa(String.fromCharCode(...bytes));
}

function buildConnectSrc(rawApiUrl: string | undefined): string {
  if (rawApiUrl === "") {
    return "connect-src 'self'";
  }
  if (typeof rawApiUrl === "string") {
    try {
      const origin = new URL(rawApiUrl).origin;
      if (origin && origin !== "null") {
        return `connect-src 'self' ${origin}`;
      }
    } catch {
      // Relative or malformed URL falls back to same-origin.
    }
    return "connect-src 'self'";
  }
  return "connect-src 'self' http://127.0.0.1:8000 http://localhost:8000";
}

function buildContentSecurityPolicy(
  nonce: string,
  isProduction: boolean,
  rawApiUrl: string | undefined,
): string {
  const scriptSrc = isProduction
    ? `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'`
    : `script-src 'self' 'nonce-${nonce}' 'strict-dynamic' 'unsafe-eval'`;

  return [
    "default-src 'self'",
    scriptSrc,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "font-src 'self'",
    buildConnectSrc(rawApiUrl),
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ") + ";";
}

export function middleware(request: NextRequest): NextResponse {
  const nonce = generateNonce();
  const isProduction = process.env.NODE_ENV === "production";
  const cspHeader = buildContentSecurityPolicy(
    nonce,
    isProduction,
    process.env.NEXT_PUBLIC_API_URL,
  );

  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set("Content-Security-Policy", cspHeader);

  const response = NextResponse.next({
    request: {
      headers: requestHeaders,
    },
  });
  response.headers.set("Content-Security-Policy", cspHeader);

  return response;
}

export const config = {
  matcher: [
    {
      source: "/((?!api(?:/|$)|_next/static|_next/image|favicon.ico|icon.svg).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};
