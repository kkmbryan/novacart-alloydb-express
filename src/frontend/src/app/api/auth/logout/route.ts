import { NextRequest, NextResponse } from "next/server";
import {
  SESSION_COOKIE_NAME,
  isHttpsRequest,
  resolvePublicOrigin,
} from "@/lib/appAuth";

export const dynamic = "force-dynamic";

const NO_STORE_HEADERS = {
  "Cache-Control": "no-store",
};

function isCrossSiteLogoutRequest(request: NextRequest): boolean {
  const secFetchSite = request.headers
    .get("sec-fetch-site")
    ?.trim()
    .toLowerCase();
  if (secFetchSite === "cross-site") {
    return true;
  }

  const originHeader = request.headers.get("origin")?.trim();
  if (originHeader) {
    try {
      const parsedOrigin = new URL(originHeader);
      if (
        parsedOrigin.protocol !== "http:" &&
        parsedOrigin.protocol !== "https:"
      ) {
        return true;
      }
      const expectedOrigin = resolvePublicOrigin(request).toLowerCase();
      if (
        !expectedOrigin ||
        parsedOrigin.origin.toLowerCase() !== expectedOrigin
      ) {
        return true;
      }
    } catch {
      return true;
    }
  }

  return false;
}

export async function POST(request: NextRequest): Promise<NextResponse> {
  if (isCrossSiteLogoutRequest(request)) {
    return NextResponse.json(
      { detail: "Cross-site logout request rejected" },
      { status: 403, headers: NO_STORE_HEADERS }
    );
  }

  const response = NextResponse.json(
    { authenticated: false },
    { status: 200, headers: NO_STORE_HEADERS }
  );

  response.cookies.set(SESSION_COOKIE_NAME, "", {
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: 0,
    secure: isHttpsRequest(request),
  });

  return response;
}
