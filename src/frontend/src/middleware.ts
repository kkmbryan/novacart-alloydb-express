import { NextRequest, NextResponse } from "next/server";
import {
  AUTH_USER_HEADER,
  SESSION_COOKIE_NAME,
  getSessionSecret,
  isAppLoginMode,
  parseActiveUsernames,
  resolvePublicOrigin,
  sanitizeNextPath,
  verifySessionToken,
} from "@/lib/appAuth";

const PUBLIC_AUTH_API_PATHS = new Set([
  "/api/auth/login",
  "/api/auth/logout",
  "/api/auth/session",
]);

function buildSameOriginUrl(request: NextRequest, relativeTarget: string): URL {
  return new URL(relativeTarget, resolvePublicOrigin(request));
}

function nextWithSanitizedHeaders(
  request: NextRequest,
  verifiedUsername?: string
): NextResponse {
  const requestHeaders = new Headers(request.headers);
  // Always strip client-supplied internal auth header.
  requestHeaders.delete(AUTH_USER_HEADER);
  if (verifiedUsername) {
    requestHeaders.set(AUTH_USER_HEADER, verifiedUsername);
  }
  return NextResponse.next({
    request: {
      headers: requestHeaders,
    },
  });
}

export async function middleware(request: NextRequest): Promise<NextResponse> {
  // Pass-through when IAP mode is active (default), while stripping spoofed headers.
  if (!isAppLoginMode(process.env)) {
    return nextWithSanitizedHeaders(request);
  }

  const { pathname } = request.nextUrl;
  const secret = getSessionSecret(process.env);
  const activeUsers = parseActiveUsernames(process.env.APP_AUTH_USERS_JSON);

  if (PUBLIC_AUTH_API_PATHS.has(pathname)) {
    return nextWithSanitizedHeaders(request);
  }

  if (pathname === "/login") {
    if (secret && activeUsers.size > 0) {
      const token = request.cookies.get(SESSION_COOKIE_NAME)?.value;
      const session = await verifySessionToken(token, secret);
      if (session && activeUsers.has(session.username)) {
        const safeTarget = sanitizeNextPath(
          request.nextUrl.searchParams.get("next")
        );
        const redirectResp = NextResponse.redirect(
          buildSameOriginUrl(request, safeTarget),
          307
        );
        redirectResp.headers.set("Cache-Control", "no-store");
        return redirectResp;
      }
    }
    return nextWithSanitizedHeaders(request);
  }

  const isApiPath = pathname === "/api" || pathname.startsWith("/api/");

  // Fail-closed: never grant access if session secret or active users are missing.
  if (!secret || activeUsers.size === 0) {
    if (isApiPath) {
      return NextResponse.json(
        {
          detail:
            "App authentication misconfigured: missing session secret or active users",
        },
        {
          status: 503,
          headers: { "Cache-Control": "no-store" },
        }
      );
    }
    return new NextResponse(
      "App authentication is enabled but not configured.",
      {
        status: 503,
        headers: {
          "Cache-Control": "no-store",
          "Content-Type": "text/plain; charset=utf-8",
        },
      }
    );
  }

  const token = request.cookies.get(SESSION_COOKIE_NAME)?.value;
  const session = await verifySessionToken(token, secret);

  if (session && activeUsers.has(session.username)) {
    return nextWithSanitizedHeaders(request, session.username);
  }

  if (isApiPath) {
    return NextResponse.json(
      { detail: "Authentication required" },
      {
        status: 401,
        headers: { "Cache-Control": "no-store" },
      }
    );
  }

  const safeNext = sanitizeNextPath(`${pathname}${request.nextUrl.search}`);
  const loginUrl = buildSameOriginUrl(request, "/login");
  loginUrl.searchParams.set("next", safeNext);

  const redirectResp = NextResponse.redirect(loginUrl, 307);
  redirectResp.headers.set("Cache-Control", "no-store");
  return redirectResp;
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon\\.svg).*)"],
};
