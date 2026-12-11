/**
 * Pure client/edge/server utility for preventing open redirects on post-login navigation.
 */

const CONTROL_CHARS_PATTERN = /[\u0000-\u001F\u007F]/;

/**
 * Allows ONLY single-slash same-origin relative paths
 * (blocks //, /\, \, ://, ASCII control characters, and /login redirect loops).
 */
export function sanitizeNextPath(nextParam: string | null | undefined): string {
  if (!nextParam || typeof nextParam !== "string") {
    return "/";
  }

  if (
    !nextParam.startsWith("/") ||
    nextParam.startsWith("//") ||
    nextParam.startsWith("/\\") ||
    nextParam.includes("\\") ||
    nextParam.includes("://") ||
    CONTROL_CHARS_PATTERN.test(nextParam)
  ) {
    return "/";
  }

  try {
    const sentinelOrigin = "https://auth-sentinel.invalid";
    const parsed = new URL(nextParam, sentinelOrigin);
    if (parsed.origin !== sentinelOrigin) {
      return "/";
    }
    if (
      !parsed.pathname.startsWith("/") ||
      parsed.pathname.startsWith("//") ||
      parsed.pathname === "/login" ||
      parsed.pathname.startsWith("/login/")
    ) {
      return "/";
    }
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return "/";
  }
}
