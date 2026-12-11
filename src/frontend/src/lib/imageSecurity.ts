/**
 * Strict security validator for private GCS image proxy keys (/api/images/[...key])
 * and proxied backend API paths (/api/[...path]).
 *
 * Image proxy allows ONLY:
 *   - catalog-images/<safe-filename>
 *   - demo-query-photos/<safe-filename>
 *
 * Rejects path traversal (".."), leading slashes, backslashes, control chars,
 * nested traversal encodings, and arbitrary GCS prefixes with HTTP 400.
 */

export const ALLOWED_GCS_IMAGE_PREFIXES = [
  "catalog-images/",
  "demo-query-photos/",
] as const;

const SAFE_OBJECT_KEY_PATTERN =
  /^(catalog-images|demo-query-photos)\/[A-Za-z0-9][A-Za-z0-9._-]{0,160}\.(jpg|jpeg|png|webp)$/i;

export interface ImageKeyValidationResult {
  valid: boolean;
  key?: string;
  contentType?: string;
  reason?: string;
}

export function inferImageContentType(key: string): string {
  const lower = key.toLowerCase();
  if (lower.endsWith(".png")) return "image/png";
  if (lower.endsWith(".webp")) return "image/webp";
  return "image/jpeg";
}

export function validateGcsImageKey(
  rawSegments: string[] | string | undefined | null
): ImageKeyValidationResult {
  if (!rawSegments) {
    return { valid: false, reason: "Missing image key." };
  }

  const segments = Array.isArray(rawSegments) ? rawSegments : [rawSegments];
  if (segments.length === 0) {
    return { valid: false, reason: "Empty image key." };
  }

  const decodedSegments: string[] = [];
  for (const rawSeg of segments) {
    if (typeof rawSeg !== "string" || rawSeg.length === 0) {
      return { valid: false, reason: "Invalid empty path segment." };
    }
    let decoded: string;
    try {
      decoded = decodeURIComponent(rawSeg);
    } catch {
      return { valid: false, reason: "Malformed URI encoding in image key." };
    }
    if (
      decoded.includes("..") ||
      decoded.includes("\\") ||
      decoded.startsWith("/") ||
      /[\x00-\x1f\x7f]/.test(decoded)
    ) {
      return {
        valid: false,
        reason: "Disallowed path traversal or control characters.",
      };
    }
    decodedSegments.push(decoded);
  }

  const joined = decodedSegments.join("/");
  if (
    joined.startsWith("/") ||
    joined.includes("..") ||
    joined.includes("//") ||
    joined.includes("\\") ||
    /[\x00-\x1f\x7f]/.test(joined)
  ) {
    return { valid: false, reason: "Disallowed path characters." };
  }

  const hasAllowedPrefix = ALLOWED_GCS_IMAGE_PREFIXES.some((prefix) =>
    joined.startsWith(prefix)
  );
  if (!hasAllowedPrefix) {
    return {
      valid: false,
      reason: `Prefix not allowed. Expected one of: ${ALLOWED_GCS_IMAGE_PREFIXES.join(", ")}`,
    };
  }

  if (!SAFE_OBJECT_KEY_PATTERN.test(joined)) {
    return {
      valid: false,
      reason: "Invalid object filename or unsupported image extension.",
    };
  }

  return {
    valid: true,
    key: joined,
    contentType: inferImageContentType(joined),
  };
}

export interface BackendPathValidationResult {
  valid: boolean;
  upstreamPath?: string;
  reason?: string;
}

export function validateBackendProxyPath(
  rawSegments: string[] | undefined | null
): BackendPathValidationResult {
  if (!rawSegments || rawSegments.length === 0) {
    return { valid: false, reason: "Missing API path." };
  }

  const decodedSegments: string[] = [];
  for (const seg of rawSegments) {
    if (!seg) {
      return { valid: false, reason: "Empty API path segment." };
    }
    let decoded: string;
    try {
      decoded = decodeURIComponent(seg);
    } catch {
      return { valid: false, reason: "Malformed URI encoding." };
    }
    if (
      decoded.includes("..") ||
      decoded.includes("\\") ||
      decoded.includes("/") ||
      decoded.includes("://") ||
      /[\x00-\x1f\x7f]/.test(decoded)
    ) {
      return { valid: false, reason: "Invalid API path segment." };
    }
    decodedSegments.push(decoded);
  }

  if (
    decodedSegments.length === 1 &&
    (decodedSegments[0] === "health" || decodedSegments[0] === "healthz")
  ) {
    return { valid: true, upstreamPath: `/${decodedSegments[0]}` };
  }

  if (decodedSegments[0] === "v1" && decodedSegments.length >= 2) {
    return { valid: true, upstreamPath: `/api/${decodedSegments.join("/")}` };
  }

  return {
    valid: false,
    reason:
      "Unsupported API route. Only /api/health, /api/healthz, and /api/v1/* are allowed.",
  };
}
