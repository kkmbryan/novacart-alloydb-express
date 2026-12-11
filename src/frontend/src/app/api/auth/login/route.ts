import { NextRequest, NextResponse } from "next/server";
import {
  SESSION_COOKIE_NAME,
  getSessionSecret,
  getSessionTtlSeconds,
  isAppLoginMode,
  isHttpsRequest,
  signSessionToken,
} from "@/lib/appAuth";
import {
  LoginRateLimiter,
  authenticateUser,
  extractClientIp,
  parseAuthUsers,
} from "@/lib/passwordAuth";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const NO_STORE_HEADERS = {
  "Cache-Control": "no-store",
};

const loginRateLimiter = new LoginRateLimiter({
  maxAttempts: 10,
  windowMs: 15 * 60 * 1000,
});

function rateLimitResponse(retryAfterSeconds: number): NextResponse {
  return NextResponse.json(
    { detail: "Too many login attempts. Please try again later." },
    {
      status: 429,
      headers: {
        ...NO_STORE_HEADERS,
        "Retry-After": String(retryAfterSeconds),
      },
    }
  );
}

export async function POST(request: NextRequest): Promise<NextResponse> {
  if (!isAppLoginMode(process.env)) {
    return NextResponse.json(
      { detail: "App login is not enabled" },
      { status: 404, headers: NO_STORE_HEADERS }
    );
  }

  const secret = getSessionSecret(process.env);
  const users = parseAuthUsers(process.env.APP_AUTH_USERS_JSON);
  if (!secret || users.length === 0) {
    return NextResponse.json(
      { detail: "Authentication is not configured" },
      { status: 503, headers: NO_STORE_HEADERS }
    );
  }

  const clientIp = extractClientIp(request.headers, process.env);
  const ipKey = `ip:${clientIp}`;
  const ipRateCheck = loginRateLimiter.check(ipKey);
  if (!ipRateCheck.allowed) {
    return rateLimitResponse(ipRateCheck.retryAfterSeconds);
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json(
      { detail: "Invalid JSON request body" },
      { status: 400, headers: NO_STORE_HEADERS }
    );
  }

  const username =
    typeof body === "object" &&
    body !== null &&
    "username" in body &&
    typeof (body as { username: unknown }).username === "string"
      ? (body as { username: string }).username
      : "";
  const password =
    typeof body === "object" &&
    body !== null &&
    "password" in body &&
    typeof (body as { password: unknown }).password === "string"
      ? (body as { password: string }).password
      : "";

  const normalizedUsername = username.trim().toLowerCase();
  if (!normalizedUsername || !password) {
    return NextResponse.json(
      { detail: "Username and password are required" },
      { status: 400, headers: NO_STORE_HEADERS }
    );
  }

  const userKey = `user:${normalizedUsername}`;
  const userRateCheck = loginRateLimiter.check(userKey);
  if (!userRateCheck.allowed) {
    return rateLimitResponse(userRateCheck.retryAfterSeconds);
  }

  const authenticatedUser = await authenticateUser(username, password, users);
  if (!authenticatedUser) {
    loginRateLimiter.recordFailure(ipKey);
    loginRateLimiter.recordFailure(userKey);
    return NextResponse.json(
      { detail: "Invalid username or password" },
      { status: 401, headers: NO_STORE_HEADERS }
    );
  }

  loginRateLimiter.reset(ipKey);
  loginRateLimiter.reset(userKey);

  const ttlSeconds = getSessionTtlSeconds(process.env);
  const token = await signSessionToken(
    authenticatedUser.username,
    secret,
    ttlSeconds
  );

  const response = NextResponse.json(
    {
      authenticated: true,
      username: authenticatedUser.username,
    },
    { status: 200, headers: NO_STORE_HEADERS }
  );

  response.cookies.set(SESSION_COOKIE_NAME, token, {
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: ttlSeconds,
    secure: isHttpsRequest(request),
  });

  return response;
}
