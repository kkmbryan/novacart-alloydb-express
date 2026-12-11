import { NextRequest, NextResponse } from "next/server";
import { enforceAppAuthApi } from "@/lib/appAuth";
import { validateBackendProxyPath } from "@/lib/imageSecurity";
import { getBackendOidcToken } from "@/lib/oidcAuth";

export const dynamic = "force-dynamic";
export const runtime = "nodejs";

const NO_STORE_HEADER = "no-store, no-cache, must-revalidate, proxy-revalidate";
// Allow up to 95s for long AlloyDB Express AI Functions / Smart Batching / Review Pulse queries
const DEFAULT_PROXY_TIMEOUT_MS = 95_000;

function resolveProxyTimeoutMs(): number {
  const raw = process.env.BACKEND_PROXY_TIMEOUT_MS;
  if (!raw) return DEFAULT_PROXY_TIMEOUT_MS;
  const parsed = Number.parseInt(raw, 10);
  if (!Number.isFinite(parsed) || parsed < 5_000) return DEFAULT_PROXY_TIMEOUT_MS;
  return Math.min(parsed, 290_000);
}

async function proxyToBackend(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> }
): Promise<NextResponse> {
  const authError = await enforceAppAuthApi(request);
  if (authError) {
    return authError;
  }

  const { path: rawSegments } = await context.params;
  const pathCheck = validateBackendProxyPath(rawSegments);
  if (!pathCheck.valid || !pathCheck.upstreamPath) {
    return NextResponse.json(
      {
        error: "INVALID_API_PATH",
        message: pathCheck.reason ?? "Invalid API path.",
      },
      {
        status: 400,
        headers: { "Cache-Control": NO_STORE_HEADER },
      }
    );
  }

  const backendUrl = process.env.BACKEND_URL?.trim().replace(/\/+$/, "");
  if (!backendUrl) {
    return NextResponse.json(
      {
        error: "BACKEND_URL_NOT_CONFIGURED",
        message: "BACKEND_URL runtime environment variable is not set.",
      },
      {
        status: 500,
        headers: { "Cache-Control": NO_STORE_HEADER },
      }
    );
  }

  let oidcToken: string | null = null;
  try {
    oidcToken = await getBackendOidcToken(backendUrl);
  } catch (err: unknown) {
    const message =
      err instanceof Error ? err.message : "OIDC token fetch failed.";
    console.error("[api-proxy] OIDC error:", message);
    return NextResponse.json(
      { error: "OIDC_AUTH_ERROR", message },
      {
        status: 502,
        headers: { "Cache-Control": NO_STORE_HEADER },
      }
    );
  }

  const targetUrl = `${backendUrl}${pathCheck.upstreamPath}${request.nextUrl.search}`;
  const forwardHeaders = new Headers();

  const contentType = request.headers.get("content-type");
  if (contentType) {
    forwardHeaders.set("Content-Type", contentType);
  }
  const accept = request.headers.get("accept");
  if (accept) {
    forwardHeaders.set("Accept", accept);
  }
  if (oidcToken) {
    forwardHeaders.set("Authorization", `Bearer ${oidcToken}`);
  }

  let rawBody: ArrayBuffer | undefined;
  if (request.method !== "GET" && request.method !== "HEAD") {
    rawBody = await request.arrayBuffer();
  }

  const timeoutMs = resolveProxyTimeoutMs();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const onClientAbort = () => controller.abort();
  request.signal.addEventListener("abort", onClientAbort, { once: true });

  try {
    const upstreamResp = await fetch(targetUrl, {
      method: request.method,
      headers: forwardHeaders,
      body: rawBody && rawBody.byteLength > 0 ? rawBody : undefined,
      cache: "no-store",
      redirect: "manual",
      signal: controller.signal,
    });

    const respBytes = await upstreamResp.arrayBuffer();
    const outHeaders = new Headers();
    const respContentType =
      upstreamResp.headers.get("content-type") ?? "application/json";
    outHeaders.set("Content-Type", respContentType);
    outHeaders.set("Cache-Control", NO_STORE_HEADER);
    outHeaders.set("Pragma", "no-cache");
    outHeaders.set("Expires", "0");

    return new NextResponse(respBytes, {
      status: upstreamResp.status,
      headers: outHeaders,
    });
  } catch (err: unknown) {
    const isAbort =
      err instanceof Error &&
      (err.name === "AbortError" || err.name === "TimeoutError");
    const message = isAbort
      ? `Upstream backend timed out after ${Math.round(timeoutMs / 1000)}s.`
      : err instanceof Error
        ? err.message
        : "Upstream backend unreachable.";
    console.error("[api-proxy] Upstream fetch error:", {
      targetUrl,
      timeoutMs,
      isAbort,
      message,
    });
    return NextResponse.json(
      {
        error: isAbort ? "BACKEND_UPSTREAM_TIMEOUT" : "BACKEND_UPSTREAM_ERROR",
        message,
      },
      {
        status: isAbort ? 504 : 502,
        headers: { "Cache-Control": NO_STORE_HEADER },
      }
    );
  } finally {
    clearTimeout(timer);
    request.signal.removeEventListener("abort", onClientAbort);
  }
}

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> }
): Promise<NextResponse> {
  return proxyToBackend(request, context);
}

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> }
): Promise<NextResponse> {
  return proxyToBackend(request, context);
}
