import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { NextRequest } from "next/server";
import {
  AUTH_USER_HEADER,
  SESSION_COOKIE_NAME,
  getSessionTtlSeconds,
  isAppLoginMode,
  parseActiveUsernames,
  resolvePublicOrigin,
  sanitizeNextPath,
  signSessionToken,
  verifySessionToken,
} from "@/lib/appAuth";
import {
  LoginRateLimiter,
  authenticateUser,
  extractClientIp,
  verifyScryptHash,
} from "@/lib/passwordAuth";
import { middleware } from "@/middleware";
import { POST as loginPost } from "@/app/api/auth/login/route";
import { POST as logoutPost } from "@/app/api/auth/logout/route";
import { GET as sessionGet } from "@/app/api/auth/session/route";

const TEST_SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef";

// Cross-language vector matching scripts/hash_password.py (Python hashlib.scrypt)
const PYTHON_SCRYPT_PASSWORD = "NovaCart!2026#Express";
const PYTHON_SCRYPT_HASH =
  "scrypt$16384$8$1$ASNFZ4mrze8BI0VniavN7w==$vAApYElmwrgVmlznJdxDTHzK+O+0mKgboSDwdeaHjWss7sSG8L+P158F2VUejOdftvg2W+XK3VzbJN6jOiTClA==";

const DEFAULT_USERS_JSON = JSON.stringify([
  { username: "demo-judge", password_hash: PYTHON_SCRYPT_HASH },
]);

describe("NovaCart Dual-Mode Auth (IAP & Fail-Closed app_login)", () => {
  const originalEnv = { ...process.env };

  beforeEach(() => {
    delete process.env.APP_AUTH_MODE;
    delete process.env.FRONTEND_AUTH_MODE;
    delete process.env.APP_AUTH_SESSION_SECRET;
    delete process.env.APP_AUTH_USERS_JSON;
  });

  afterEach(() => {
    process.env = { ...originalEnv };
  });

  it("activates app_login strictly and defaults cleanly to IAP", () => {
    expect(isAppLoginMode({})).toBe(false);
    expect(isAppLoginMode({ FRONTEND_AUTH_MODE: "iap" })).toBe(false);
    expect(isAppLoginMode({ APP_AUTH_MODE: "iap" })).toBe(false);
    expect(isAppLoginMode({ APP_AUTH_MODE: "app_login" })).toBe(true);
    expect(isAppLoginMode({ FRONTEND_AUTH_MODE: "app_login" })).toBe(true);
  });

  it("clamps session TTL hours to 1..168 and defaults to 12h", () => {
    expect(getSessionTtlSeconds({})).toBe(12 * 3600);
    expect(getSessionTtlSeconds({ APP_AUTH_SESSION_TTL_HOURS: "0" })).toBe(3600);
    expect(getSessionTtlSeconds({ APP_AUTH_SESSION_TTL_HOURS: "999" })).toBe(
      168 * 3600
    );
  });

  it("signs, verifies, and rejects tampered or expired HMAC-SHA256 session tokens", async () => {
    const now = 1_700_000_000;
    const token = await signSessionToken("demo-judge", TEST_SECRET, 3600, now);
    expect(await verifySessionToken(token, TEST_SECRET, now + 30)).toEqual({
      username: "demo-judge",
      exp: now + 3600,
    });

    const [payloadPart, sigPart] = token.split(".");
    const tamperedSig = (sigPart[0] === "A" ? "B" : "A") + sigPart.slice(1);
    expect(
      await verifySessionToken(`${payloadPart}.${tamperedSig}`, TEST_SECRET, now + 30)
    ).toBeNull();
    expect(await verifySessionToken(token, TEST_SECRET, now + 3601)).toBeNull();
  });

  it("verifies Python scripts/hash_password.py scrypt hashes in Node.js", async () => {
    expect(await verifyScryptHash(PYTHON_SCRYPT_PASSWORD, PYTHON_SCRYPT_HASH)).toBe(
      true
    );
    expect(await verifyScryptHash("WrongPassword", PYTHON_SCRYPT_HASH)).toBe(false);

    const matched = await authenticateUser("demo-judge", PYTHON_SCRYPT_PASSWORD, [
      { username: "demo-judge", password_hash: PYTHON_SCRYPT_HASH },
    ]);
    expect(matched?.username).toBe("demo-judge");
  });

  it("prevents open redirects and resolves safe public origins", () => {
    expect(sanitizeNextPath("/?q=espresso")).toBe("/?q=espresso");
    expect(sanitizeNextPath("//evil.example/phish")).toBe("/");
    expect(sanitizeNextPath("https://evil.example")).toBe("/");
    expect(sanitizeNextPath("/login")).toBe("/");

    const req = new NextRequest("http://0.0.0.0:8080/api/v1/health", {
      headers: {
        host: "novacart.example.run.app",
        "x-forwarded-proto": "https",
      },
    });
    expect(resolvePublicOrigin(req)).toBe("https://novacart.example.run.app");
  });

  it("enforces rightmost-hop IP extraction and sliding-window rate limits", () => {
    const headers = new Headers({
      "x-forwarded-for": "1.2.3.4, 203.0.113.42",
    });
    expect(extractClientIp(headers)).toBe("203.0.113.42");

    const limiter = new LoginRateLimiter({ maxAttempts: 2, windowMs: 60_000 });
    expect(limiter.recordFailure("ip:203.0.113.42", 1000).allowed).toBe(true);
    expect(limiter.recordFailure("ip:203.0.113.42", 2000).allowed).toBe(false);
    expect(limiter.check("ip:203.0.113.42", 3000).allowed).toBe(false);
    expect(limiter.check("ip:203.0.113.42", 62_000).allowed).toBe(true);
  });

  it("passes through in IAP mode while stripping spoofed internal auth headers", async () => {
    process.env.FRONTEND_AUTH_MODE = "iap";
    const req = new NextRequest("https://novacart.example.run.app/", {
      headers: { [AUTH_USER_HEADER]: "spoofed-admin" },
    });
    const resp = await middleware(req);
    expect(resp.status).toBe(200);
    expect(resp.headers.get("x-middleware-request-" + AUTH_USER_HEADER)).toBeNull();
  });

  it("fails closed (503) in app_login mode when secrets are missing, and guards routes (401/307)", async () => {
    process.env.APP_AUTH_MODE = "app_login";

    // Missing secrets -> 503 fail-closed
    const misconfReq = new NextRequest("https://novacart.example.run.app/api/v1/health");
    expect((await middleware(misconfReq)).status).toBe(503);

    // Properly configured -> unauthenticated API returns 401, page redirects 307 to /login
    process.env.APP_AUTH_SESSION_SECRET = TEST_SECRET;
    process.env.APP_AUTH_USERS_JSON = DEFAULT_USERS_JSON;
    expect(parseActiveUsernames(DEFAULT_USERS_JSON).has("demo-judge")).toBe(true);

    const apiResp = await middleware(
      new NextRequest("https://novacart.example.run.app/api/v1/search/combo")
    );
    expect(apiResp.status).toBe(401);

    const pageResp = await middleware(
      new NextRequest("https://novacart.example.run.app/?tab=radar")
    );
    expect(pageResp.status).toBe(307);
    expect(pageResp.headers.get("location")).toContain("/login?next=");
  });

  it("handles /api/auth/login, /api/auth/session, and CSRF-checked /api/auth/logout", async () => {
    process.env.APP_AUTH_MODE = "app_login";
    process.env.APP_AUTH_SESSION_SECRET = TEST_SECRET;
    process.env.APP_AUTH_USERS_JSON = DEFAULT_USERS_JSON;

    const loginReq = new NextRequest("https://novacart.example.run.app/api/auth/login", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "x-forwarded-proto": "https",
        "x-forwarded-for": "198.51.100.7",
      },
      body: JSON.stringify({
        username: "demo-judge",
        password: PYTHON_SCRYPT_PASSWORD,
      }),
    });
    const loginResp = await loginPost(loginReq);
    expect(loginResp.status).toBe(200);
    const cookieVal = loginResp.cookies.get(SESSION_COOKIE_NAME)?.value;
    expect(cookieVal).toBeTruthy();

    const sessionReq = new NextRequest("https://novacart.example.run.app/api/auth/session", {
      headers: { cookie: `${SESSION_COOKIE_NAME}=${cookieVal}` },
    });
    const sessionData = await (await sessionGet(sessionReq)).json();
    expect(sessionData).toEqual({
      auth_mode: "app_login",
      authenticated: true,
      username: "demo-judge",
    });

    // Cross-site logout must be rejected with 403
    const crossSiteLogout = new NextRequest(
      "https://novacart.example.run.app/api/auth/logout",
      {
        method: "POST",
        headers: { "sec-fetch-site": "cross-site" },
      }
    );
    expect((await logoutPost(crossSiteLogout)).status).toBe(403);
  });
});
