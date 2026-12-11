/**
 * Node.js-only password verification (non-blocking async scrypt + constant-time comparison)
 * and sliding-window login rate limiting.
 *
 * Compatible with Python `scripts/hash_password.py` hashes encoded as:
 *   scrypt$<N>$<r>$<p>$<salt_b64>$<hash_b64>
 * with default parameters N=16384, r=8, p=1, keylen=64, maxmem=64 MiB.
 *
 * IMPORTANT: Never import this file from Edge Middleware (`middleware.ts`).
 */

import { scrypt, timingSafeEqual, type ScryptOptions } from "node:crypto";

export const SCRYPT_DEFAULT_N = 16384;
export const SCRYPT_DEFAULT_R = 8;
export const SCRYPT_DEFAULT_P = 1;
export const SCRYPT_DEFAULT_KEYLEN = 64;
export const SCRYPT_MAXMEM = 64 * 1024 * 1024;

const MIN_SCRYPT_N = 1024;
const MAX_SCRYPT_N = 131072;
const MIN_SCRYPT_R = 1;
const MAX_SCRYPT_R = 16;
const MIN_SCRYPT_P = 1;
const MAX_SCRYPT_P = 8;
const MIN_SALT_BYTES = 8;
const MAX_SALT_BYTES = 128;
const MIN_HASH_BYTES = 32;
const MAX_HASH_BYTES = 128;
const MAX_PASSWORD_LENGTH = 1024;

const DEFAULT_TRUSTED_PROXY_HOPS = 1;
const MIN_TRUSTED_PROXY_HOPS = 1;
const MAX_TRUSTED_PROXY_HOPS = 5;

const STRICT_INT_PATTERN = /^\d+$/;
const STD_B64_PATTERN = /^[A-Za-z0-9+/]+={0,2}$/;
const URL_B64_PATTERN = /^[A-Za-z0-9_-]+={0,2}$/;

const DUMMY_SCRYPT_HASH =
  "scrypt$16384$8$1$AQEBAQEBAQEBAQEBAQEBAQ==$" +
  "AgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAg==";

export interface AuthUserRecord {
  username: string;
  password_hash: string;
}

export interface RateLimitDecision {
  allowed: boolean;
  remaining: number;
  retryAfterSeconds: number;
}

export interface LoginRateLimiterOptions {
  maxAttempts?: number;
  windowMs?: number;
  maxEntries?: number;
  pruneIntervalMs?: number;
}

function isPowerOfTwo(value: number): boolean {
  return value > 0 && (value & (value - 1)) === 0;
}

function scryptAsync(
  password: Buffer,
  salt: Buffer,
  keylen: number,
  options: ScryptOptions
): Promise<Buffer> {
  return new Promise((resolve, reject) => {
    scrypt(password, salt, keylen, options, (err, derivedKey) => {
      if (err) {
        reject(err);
        return;
      }
      resolve(derivedKey);
    });
  });
}

function decodeBase64Strict(encoded: string): Buffer | null {
  if (!encoded || encoded.length > 512) {
    return null;
  }

  const isStd = STD_B64_PATTERN.test(encoded);
  const isUrl = URL_B64_PATTERN.test(encoded);
  if (!isStd && !isUrl) {
    return null;
  }

  if (encoded.includes("=") && encoded.length % 4 !== 0) {
    return null;
  }

  const stripped = encoded.replace(/=+$/, "");
  if (stripped.length % 4 === 1) {
    return null;
  }

  const normalized = isUrl
    ? stripped.replace(/-/g, "+").replace(/_/g, "/")
    : stripped;
  const padLen = (4 - (normalized.length % 4)) % 4;
  const padded = normalized + "=".repeat(padLen);

  const decoded = Buffer.from(padded, "base64");
  if (decoded.length === 0) {
    return null;
  }
  if (decoded.toString("base64") !== padded) {
    return null;
  }
  return decoded;
}

export function parseAuthUsers(rawJson: string | undefined): AuthUserRecord[] {
  if (!rawJson || typeof rawJson !== "string" || !rawJson.trim()) {
    return [];
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(rawJson);
  } catch {
    return [];
  }

  if (!Array.isArray(parsed)) {
    return [];
  }

  const records: AuthUserRecord[] = [];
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
    if (!username || !passwordHash) {
      continue;
    }
    records.push({
      username,
      password_hash: passwordHash,
    });
  }

  return records;
}

export async function verifyScryptHash(
  password: string,
  encodedHash: string
): Promise<boolean> {
  if (
    typeof password !== "string" ||
    typeof encodedHash !== "string" ||
    password.length === 0 ||
    password.length > MAX_PASSWORD_LENGTH
  ) {
    return false;
  }

  const parts = encodedHash.trim().split("$");
  if (parts.length !== 6) {
    return false;
  }

  const [prefix, nRaw, rRaw, pRaw, saltB64, hashB64] = parts;
  if (prefix !== "scrypt") {
    return false;
  }
  if (
    !STRICT_INT_PATTERN.test(nRaw) ||
    !STRICT_INT_PATTERN.test(rRaw) ||
    !STRICT_INT_PATTERN.test(pRaw)
  ) {
    return false;
  }

  const N = Number(nRaw);
  const r = Number(rRaw);
  const p = Number(pRaw);

  if (
    !Number.isSafeInteger(N) ||
    !Number.isSafeInteger(r) ||
    !Number.isSafeInteger(p) ||
    N < MIN_SCRYPT_N ||
    N > MAX_SCRYPT_N ||
    !isPowerOfTwo(N) ||
    r < MIN_SCRYPT_R ||
    r > MAX_SCRYPT_R ||
    p < MIN_SCRYPT_P ||
    p > MAX_SCRYPT_P
  ) {
    return false;
  }

  if (128 * r * (N + p + 2) > SCRYPT_MAXMEM) {
    return false;
  }

  const salt = decodeBase64Strict(saltB64);
  const expectedHash = decodeBase64Strict(hashB64);
  if (
    !salt ||
    !expectedHash ||
    salt.length < MIN_SALT_BYTES ||
    salt.length > MAX_SALT_BYTES ||
    expectedHash.length < MIN_HASH_BYTES ||
    expectedHash.length > MAX_HASH_BYTES
  ) {
    return false;
  }

  try {
    const derived = await scryptAsync(
      Buffer.from(password, "utf8"),
      salt,
      expectedHash.length,
      { N, r, p, maxmem: SCRYPT_MAXMEM }
    );
    if (derived.length !== expectedHash.length) {
      return false;
    }
    return timingSafeEqual(derived, expectedHash);
  } catch {
    return false;
  }
}

export async function authenticateUser(
  username: string,
  password: string,
  users: AuthUserRecord[]
): Promise<AuthUserRecord | null> {
  if (typeof username !== "string" || typeof password !== "string") {
    return null;
  }

  const trimmedUsername = username.trim();
  if (
    !trimmedUsername ||
    password.length === 0 ||
    password.length > MAX_PASSWORD_LENGTH
  ) {
    return null;
  }

  let matched: AuthUserRecord | null = null;
  for (const record of users) {
    if (record.username === trimmedUsername && matched === null) {
      matched = record;
    }
  }

  const candidateHash = matched ? matched.password_hash : DUMMY_SCRYPT_HASH;
  const verified = await verifyScryptHash(password, candidateHash);

  if (!matched || !verified) {
    return null;
  }
  return matched;
}

export function getTrustedProxyHops(
  env: Record<string, string | undefined> = process.env
): number {
  const raw = env.APP_AUTH_TRUSTED_PROXY_HOPS?.trim();
  if (!raw) {
    return DEFAULT_TRUSTED_PROXY_HOPS;
  }
  const parsed = Number(raw);
  if (!Number.isFinite(parsed)) {
    return DEFAULT_TRUSTED_PROXY_HOPS;
  }
  return Math.min(
    MAX_TRUSTED_PROXY_HOPS,
    Math.max(MIN_TRUSTED_PROXY_HOPS, Math.trunc(parsed))
  );
}

export function extractClientIp(
  headers: Headers,
  env: Record<string, string | undefined> = process.env
): string {
  const xff = headers.get("x-forwarded-for");
  if (xff) {
    const hops = xff
      .split(",")
      .map((part) => part.trim())
      .filter((part) => part.length > 0);
    if (hops.length > 0) {
      const trustedHops = getTrustedProxyHops(env);
      const selected = hops[Math.max(0, hops.length - trustedHops)];
      if (selected) {
        return selected.slice(0, 128);
      }
    }
  }
  const realIp = headers.get("x-real-ip")?.trim();
  if (realIp) {
    return realIp.slice(0, 128);
  }
  return "unknown";
}

export class LoginRateLimiter {
  readonly maxAttempts: number;
  readonly windowMs: number;
  readonly maxEntries: number;
  private readonly pruneIntervalMs: number;
  private readonly buckets = new Map<string, number[]>();
  private lastPruneAt = 0;

  constructor(options: LoginRateLimiterOptions = {}) {
    this.maxAttempts = options.maxAttempts ?? 10;
    this.windowMs = options.windowMs ?? 15 * 60 * 1000;
    this.maxEntries = options.maxEntries ?? 10_000;
    this.pruneIntervalMs = options.pruneIntervalMs ?? 60 * 1000;
  }

  private getActiveTimestamps(key: string, now: number): number[] {
    const cutoff = now - this.windowMs;
    const existing = this.buckets.get(key);
    if (!existing || existing.length === 0) {
      return [];
    }
    const active = existing.filter((ts) => ts > cutoff);
    if (active.length === 0) {
      this.buckets.delete(key);
    } else if (active.length !== existing.length) {
      this.buckets.set(key, active);
    }
    return active;
  }

  private maybePrune(now: number): void {
    if (
      this.buckets.size >= this.maxEntries ||
      now - this.lastPruneAt >= this.pruneIntervalMs
    ) {
      this.prune(now);
    }
  }

  prune(nowMs: number = Date.now()): void {
    const cutoff = nowMs - this.windowMs;
    for (const [key, timestamps] of this.buckets.entries()) {
      const active = timestamps.filter((ts) => ts > cutoff);
      if (active.length === 0) {
        this.buckets.delete(key);
      } else if (active.length !== timestamps.length) {
        this.buckets.set(key, active);
      }
    }

    while (this.buckets.size > this.maxEntries) {
      const oldestKey = this.buckets.keys().next().value;
      if (oldestKey === undefined) break;
      this.buckets.delete(oldestKey);
    }

    this.lastPruneAt = nowMs;
  }

  check(key: string, nowMs: number = Date.now()): RateLimitDecision {
    const safeKey = key.trim() || "unknown";
    const active = this.getActiveTimestamps(safeKey, nowMs);

    if (active.length >= this.maxAttempts) {
      const oldestInWindow = active[0];
      const retryAfterSeconds = Math.max(
        1,
        Math.ceil((oldestInWindow + this.windowMs - nowMs) / 1000)
      );
      return {
        allowed: false,
        remaining: 0,
        retryAfterSeconds,
      };
    }

    return {
      allowed: true,
      remaining: this.maxAttempts - active.length,
      retryAfterSeconds: 0,
    };
  }

  recordFailure(key: string, nowMs: number = Date.now()): RateLimitDecision {
    const safeKey = key.trim() || "unknown";
    this.maybePrune(nowMs);

    const active = this.getActiveTimestamps(safeKey, nowMs);
    active.push(nowMs);
    this.buckets.delete(safeKey);
    this.buckets.set(safeKey, active);

    if (active.length >= this.maxAttempts) {
      const oldestInWindow = active[0];
      const retryAfterSeconds = Math.max(
        1,
        Math.ceil((oldestInWindow + this.windowMs - nowMs) / 1000)
      );
      return {
        allowed: false,
        remaining: 0,
        retryAfterSeconds,
      };
    }

    return {
      allowed: true,
      remaining: this.maxAttempts - active.length,
      retryAfterSeconds: 0,
    };
  }

  reset(key: string): void {
    const safeKey = key.trim() || "unknown";
    this.buckets.delete(safeKey);
  }

  get size(): number {
    return this.buckets.size;
  }
}
