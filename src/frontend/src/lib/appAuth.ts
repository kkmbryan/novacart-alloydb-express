/**
 * Edge-compatible session token, host/origin validation, and API auth enforcement
 * utilities for optional NovaCart app-level login mode.
 *
 * Strictly uses Web Standard APIs (`crypto.subtle`, `TextEncoder`, `TextDecoder`,
 * `atob`, `btoa`) and `next/server` with ZERO Node.js built-in imports so it runs
 * identically in Next.js Edge Middleware, Node.js Route Handlers, and Vitest.
 */

import { NextRequest, NextResponse } from "next/server";
export { sanitizeNextPath } from "./safeRedirect";

export const SESSION_COOKIE_NAME = "novacart_session";
export const AUTH_USER_HEADER = "x-novacart-auth-user";
export const MIN_SESSION_SECRET_LENGTH = 32;
export const DEFAULT_SESSION_TTL_HOURS = 12;
export const MIN_SESSION_TTL_HOURS = 1;
export const MAX_SESSION_TTL_HOURS = 168;

const MAX_TOKEN_LENGTH = 2048;
const HMAC_SHA256_BYTES = 32;
const BASE64URL_PATTERN = /^[A-Za-z0-9_-]+$/;
const VALID_HOST_PATTERN = /^[a-zA-Z0-9.-]+(?::\d{1,5})?$/;

export type AppAuthMode = "iap" | "app_login";

export interface VerifiedSession {
  username: string;
  exp: number;
}

export interface AuthSessionResponse {
  auth_mode: AppAuthMode;
  authenticated: boolean;
  username: string | null;
}

interface RawSessionPayload {
  u: string;
  iat: number;
  exp: number;
}

const textEncoder = new TextEncoder();
const textDecoder = new TextDecoder("utf-8", { fatal: true });

function utf8ToBytes(value: string): Uint8Array<ArrayBuffer> {
  const encoded = textEncoder.encode(value);
  const out = new Uint8Array(new ArrayBuffer(encoded.byteLength));
  out.set(encoded);
  return out;
}

function bytesToBase64Url(bytes: Uint8Array): string {
  let binary = "";
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary)
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/g, "");
}

function base64UrlToBytes(input: string): Uint8Array<ArrayBuffer> | null {
  if (!input || !BASE64URL_PATTERN.test(input) || input.length % 4 === 1) {
    return null;
  }
  const base64 = input.replace(/-/g, "+").replace(/_/g, "/");
  const padLen = (4 - (base64.length % 4)) % 4;
  const padded = base64 + "=".repeat(padLen);

  try {
    const binary = atob(padded);
    const out = new Uint8Array(new ArrayBuffer(binary.length));
    for (let i = 0; i < binary.length; i += 1) {
      out[i] = binary.charCodeAt(i);
    }
    if (bytesToBase64Url(out) !== input) {
      return null;
    }
    return out;
  } catch {
    return null;
  }
}

async function importHmacKey(
  secret: string,
  usages: KeyUsage[]
): Promise<CryptoKey> {
  return crypto.subtle.importKey(
    "raw",
    utf8ToBytes(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    usages
  );
}

function parseValidatedHost(raw: string | null | undefined): string | null {
  if (!raw) {
    return null;
  }
  const first = raw.split(",")[0]?.trim();
  if (!first || first.length > 255) {
    return null;
  }
  if (!VALID_HOST_PATTERN.test(first)) {
    return null;
  }
  if (first.startsWith(".") || first.endsWith(".") || first.includes("..")) {
    return null;
  }
  const colonIdx = first.lastIndexOf(":");
  if (colonIdx !== -1) {
    const hostPart = first.slice(0, colonIdx);
    const portNum = Number(first.slice(colonIdx + 1));
    if (
      !hostPart ||
      !Number.isInteger(portNum) ||
      portNum < 1 ||
      portNum > 65535
    ) {
      return null;
    }
  }
  return first;
}

function isWildcardBindHost(host: string): boolean {
  const hostname = host.split(":")[0]?.toLowerCase();
  return hostname === "0.0.0.0";
}

/**
 * Returns true strictly when APP_AUTH_MODE (or FRONTEND_AUTH_MODE fallback)
 * is explicitly configured to "app_login".
 * Any other value ("iap", unset, empty) preserves IAP pass-through cleanly.
 */
export function isAppLoginMode(
  env: Record<string, string | undefined> = process.env
): boolean {
  const raw = env.APP_AUTH_MODE ?? env.FRONTEND_AUTH_MODE;
  return raw?.trim().toLowerCase() === "app_login";
}

/**
 * Returns a validated session signing secret (>= 32 non-whitespace characters),
 * or null when missing/too short so callers fail closed with HTTP 503.
 */
export function getSessionSecret(
  env: Record<string, string | undefined> = process.env
): string | null {
  const raw = env.APP_AUTH_SESSION_SECRET?.trim();
  if (!raw || raw.length < MIN_SESSION_SECRET_LENGTH) {
    return null;
  }
  return raw;
}

/**
 * Parses APP_AUTH_SESSION_TTL_HOURS (default 12, clamped to 1..168) and returns TTL in seconds.
 */
export function getSessionTtlSeconds(
  env: Record<string, string | undefined> = process.env
): number {
  const raw = env.APP_AUTH_SESSION_TTL_HOURS?.trim();
  if (!raw) {
    return DEFAULT_SESSION_TTL_HOURS * 3600;
  }
  const parsed = Number(raw);
  if (!Number.isFinite(parsed)) {
    return DEFAULT_SESSION_TTL_HOURS * 3600;
  }
  const clampedHours = Math.min(
    MAX_SESSION_TTL_HOURS,
    Math.max(MIN_SESSION_TTL_HOURS, Math.trunc(parsed))
  );
  return clampedHours * 3600;
}

/**
 * Edge-safe parser returning the set of active configured usernames from
 * `APP_AUTH_USERS_JSON`. Never throws on missing or malformed JSON.
 */
export function parseActiveUsernames(rawJson: string | undefined): Set<string> {
  const usernames = new Set<string>();
  if (!rawJson || typeof rawJson !== "string" || !rawJson.trim()) {
    return usernames;
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(rawJson);
  } catch {
    return usernames;
  }

  if (!Array.isArray(parsed)) {
    return usernames;
  }

  for (const item of parsed) {
    if (typeof item !== "object" || item === null) {
      continue;
    }
    const candidate = item as Record<string, unknown>;
    if (
      typeof candidate.username !== "string" ||
      typeof candidate.password_hash !== "string"
    ) {
      continue;
    }
    const username = candidate.username.trim();
    const passwordHash = candidate.password_hash.trim();
    if (username && passwordHash) {
      usernames.add(username);
    }
  }

  return usernames;
}

/**
 * Signs a compact HMAC-SHA256 session token: `<base64url(payload)>.<base64url(sig)>`.
 */
export async function signSessionToken(
  username: string,
  secret: string,
  ttlSeconds: number,
  nowSec?: number
): Promise<string> {
  if (
    typeof secret !== "string" ||
    secret.length < MIN_SESSION_SECRET_LENGTH ||
    secret.trim().length < MIN_SESSION_SECRET_LENGTH
  ) {
    throw new Error(
      `Session secret must be at least ${MIN_SESSION_SECRET_LENGTH} characters.`
    );
  }
  const cleanUsername = username.trim();
  if (!cleanUsername) {
    throw new Error("Session username must be non-empty.");
  }
  if (!Number.isFinite(ttlSeconds) || ttlSeconds <= 0) {
    throw new Error("Session TTL must be a positive number of seconds.");
  }

  const now =
    nowSec !== undefined ? Math.floor(nowSec) : Math.floor(Date.now() / 1000);
  const payload: RawSessionPayload = {
    u: cleanUsername,
    iat: now,
    exp: now + Math.floor(ttlSeconds),
  };

  const payloadEncoded = bytesToBase64Url(utf8ToBytes(JSON.stringify(payload)));
  const key = await importHmacKey(secret, ["sign"]);
  const signatureBuffer = await crypto.subtle.sign(
    "HMAC",
    key,
    utf8ToBytes(payloadEncoded)
  );
  const signatureEncoded = bytesToBase64Url(new Uint8Array(signatureBuffer));
  return `${payloadEncoded}.${signatureEncoded}`;
}

/**
 * Verifies an HMAC-SHA256 signed session token using constant-time Web Crypto verification.
 */
export async function verifySessionToken(
  token: string | undefined,
  secret: string,
  nowSec?: number
): Promise<VerifiedSession | null> {
  if (
    !token ||
    typeof token !== "string" ||
    token.length > MAX_TOKEN_LENGTH ||
    typeof secret !== "string" ||
    secret.length < MIN_SESSION_SECRET_LENGTH ||
    secret.trim().length < MIN_SESSION_SECRET_LENGTH
  ) {
    return null;
  }

  const dotIdx = token.indexOf(".");
  if (
    dotIdx <= 0 ||
    dotIdx !== token.lastIndexOf(".") ||
    dotIdx === token.length - 1
  ) {
    return null;
  }

  const payloadEncoded = token.slice(0, dotIdx);
  const sigEncoded = token.slice(dotIdx + 1);

  const sigBytes = base64UrlToBytes(sigEncoded);
  if (!sigBytes || sigBytes.byteLength !== HMAC_SHA256_BYTES) {
    return null;
  }

  try {
    const key = await importHmacKey(secret, ["verify"]);
    const signatureValid = await crypto.subtle.verify(
      "HMAC",
      key,
      sigBytes,
      utf8ToBytes(payloadEncoded)
    );
    if (!signatureValid) {
      return null;
    }

    const payloadBytes = base64UrlToBytes(payloadEncoded);
    if (!payloadBytes) {
      return null;
    }

    const parsed: unknown = JSON.parse(textDecoder.decode(payloadBytes));
    if (typeof parsed !== "object" || parsed === null) {
      return null;
    }

    const candidate = parsed as Partial<RawSessionPayload>;
    if (
      typeof candidate.u !== "string" ||
      candidate.u.trim().length === 0 ||
      typeof candidate.iat !== "number" ||
      !Number.isFinite(candidate.iat) ||
      typeof candidate.exp !== "number" ||
      !Number.isFinite(candidate.exp)
    ) {
      return null;
    }

    const now =
      nowSec !== undefined ? Math.floor(nowSec) : Math.floor(Date.now() / 1000);
    if (candidate.exp <= now || candidate.iat > candidate.exp) {
      return null;
    }

    return {
      username: candidate.u,
      exp: candidate.exp,
    };
  } catch {
    return null;
  }
}

export function isHttpsRequest(request: {
  headers: Headers;
  url: string;
}): boolean {
  const forwardedProto = request.headers
    .get("x-forwarded-proto")
    ?.split(",")[0]
    ?.trim()
    .toLowerCase();
  if (forwardedProto === "https") {
    return true;
  }
  if (forwardedProto === "http") {
    return false;
  }
  try {
    return new URL(request.url).protocol === "https:";
  } catch {
    return false;
  }
}

export function resolvePublicOrigin(
  request: {
    headers: Headers;
    url: string;
    nextUrl?: { protocol: string; origin: string; host: string };
  },
  env: Record<string, string | undefined> = process.env
): string {
  const fallbackUrl = new URL(request.url);
  const protocol = isHttpsRequest(request)
    ? "https:"
    : request.nextUrl?.protocol ?? fallbackUrl.protocol;

  const trustForwardedHost =
    env.APP_AUTH_TRUST_FORWARDED_HOST?.trim().toLowerCase() === "true";
  const hostHeader = parseValidatedHost(request.headers.get("host"));
  const forwardedHost = parseValidatedHost(
    request.headers.get("x-forwarded-host")
  );

  const primary = trustForwardedHost ? forwardedHost : hostHeader;
  const secondary = trustForwardedHost ? hostHeader : forwardedHost;

  let chosenHost: string | null = null;
  if (primary && !isWildcardBindHost(primary)) {
    chosenHost = primary;
  } else if (secondary && !isWildcardBindHost(secondary)) {
    chosenHost = secondary;
  } else if (primary) {
    chosenHost = primary;
  } else if (secondary) {
    chosenHost = secondary;
  }

  const finalHost = chosenHost ?? request.nextUrl?.host ?? fallbackUrl.host;
  return new URL(`${protocol}//${finalHost}`).origin;
}

/**
 * Defense-in-depth API Route Handler authentication guard.
 */
export async function enforceAppAuthApi(
  request: NextRequest,
  env: Record<string, string | undefined> = process.env
): Promise<NextResponse | null> {
  if (!isAppLoginMode(env)) {
    return null;
  }

  const secret = getSessionSecret(env);
  const activeUsers = parseActiveUsernames(env.APP_AUTH_USERS_JSON);
  if (!secret || activeUsers.size === 0) {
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

  const token = request.cookies.get(SESSION_COOKIE_NAME)?.value;
  const session = await verifySessionToken(token, secret);
  if (!session || !activeUsers.has(session.username)) {
    return NextResponse.json(
      { detail: "Authentication required" },
      {
        status: 401,
        headers: { "Cache-Control": "no-store" },
      }
    );
  }

  return null;
}
