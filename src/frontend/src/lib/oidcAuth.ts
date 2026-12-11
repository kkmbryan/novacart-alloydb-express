import { GoogleAuth } from "google-auth-library";

interface CachedToken {
  token: string;
  expiresAtMs: number;
}

const tokenCache = new Map<string, CachedToken>();
const EXPIRY_SAFETY_MARGIN_MS = 5 * 60 * 1000;

function decodeJwtExpiryMs(jwt: string): number {
  try {
    const parts = jwt.split(".");
    if (parts.length < 2) {
      return Date.now() + 30 * 60 * 1000;
    }
    const payloadJson = Buffer.from(parts[1], "base64url").toString("utf8");
    const parsed = JSON.parse(payloadJson) as { exp?: number };
    if (typeof parsed.exp === "number" && Number.isFinite(parsed.exp)) {
      return parsed.exp * 1000;
    }
  } catch {
    // Fallback to conservative 15-min TTL if token payload cannot be parsed
  }
  return Date.now() + 15 * 60 * 1000;
}

async function fetchMetadataIdToken(audience: string): Promise<string | null> {
  const metadataUrl =
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity" +
    `?audience=${encodeURIComponent(audience)}&format=full`;

  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 1200);
  try {
    const resp = await fetch(metadataUrl, {
      method: "GET",
      headers: { "Metadata-Flavor": "Google" },
      signal: controller.signal,
      cache: "no-store",
    });
    if (!resp.ok) {
      return null;
    }
    const text = (await resp.text()).trim();
    return text.length > 20 ? text : null;
  } catch {
    return null;
  } finally {
    clearTimeout(timeout);
  }
}

async function fetchGoogleAuthIdToken(audience: string): Promise<string | null> {
  try {
    const auth = new GoogleAuth();
    const client = await auth.getIdTokenClient(audience);
    const headers = await client.getRequestHeaders();
    const authHeader =
      (headers as Record<string, string | undefined>).Authorization ||
      (headers as Record<string, string | undefined>).authorization;
    if (authHeader && authHeader.toLowerCase().startsWith("bearer ")) {
      return authHeader.slice(7).trim();
    }
    return null;
  } catch {
    return null;
  }
}

/**
 * Fetch & cache a Google OIDC Identity Token targeting `audience = BACKEND_URL`.
 *
 * Resolution order:
 *   1. Explicit BACKEND_BEARER_TOKEN env var (for local Cloud Run integration tests)
 *   2. In-memory cache (5-minute expiry safety margin)
 *   3. Cloud Run Compute Metadata Server (zero-config on frontend GSA)
 *   4. google-auth-library GoogleAuth().getIdTokenClient(audience) fallback
 *   5. Null only when targeting localhost/127.0.0.1 local dev backend
 */
export async function getBackendOidcToken(backendUrl: string): Promise<string | null> {
  const audience = backendUrl.replace(/\/+$/, "");

  const explicitToken = process.env.BACKEND_BEARER_TOKEN?.trim();
  if (explicitToken) {
    return explicitToken;
  }

  const cached = tokenCache.get(audience);
  if (cached && Date.now() < cached.expiresAtMs - EXPIRY_SAFETY_MARGIN_MS) {
    return cached.token;
  }

  let token = await fetchMetadataIdToken(audience);
  if (!token) {
    token = await fetchGoogleAuthIdToken(audience);
  }

  if (token) {
    tokenCache.set(audience, {
      token,
      expiresAtMs: decodeJwtExpiryMs(token),
    });
    return token;
  }

  const isLocal =
    audience.startsWith("http://localhost") ||
    audience.startsWith("http://127.0.0.1");
  if (isLocal) {
    return null;
  }

  throw new Error(
    `Unable to obtain OIDC identity token for backend audience '${audience}'. ` +
      "Ensure Cloud Run metadata server is reachable or set BACKEND_BEARER_TOKEN for local testing."
  );
}
