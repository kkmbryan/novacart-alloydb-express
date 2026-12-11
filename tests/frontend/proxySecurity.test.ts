import { describe, expect, it } from "vitest";
import { NextRequest } from "next/server";
import {
  validateBackendProxyPath,
  validateGcsImageKey,
} from "@/lib/imageSecurity";
import { GET as imageProxyGet } from "@/app/api/images/[...key]/route";
import { GET as backendProxyGet } from "@/app/api/[...path]/route";

describe("GCS Image Proxy Security Validation", () => {
  it("allows valid catalog-images and demo-query-photos keys", () => {
    const res1 = validateGcsImageKey(["catalog-images", "9843211.jpg"]);
    expect(res1.valid).toBe(true);
    expect(res1.key).toBe("catalog-images/9843211.jpg");
    expect(res1.contentType).toBe("image/jpeg");

    const res2 = validateGcsImageKey([
      "demo-query-photos",
      "preset_02_messy_sneaker_floor.jpg",
    ]);
    expect(res2.valid).toBe(true);
    expect(res2.key).toBe("demo-query-photos/preset_02_messy_sneaker_floor.jpg");

    const res3 = validateGcsImageKey(["catalog-images", "sample_item.webp"]);
    expect(res3.valid).toBe(true);
    expect(res3.contentType).toBe("image/webp");
  });

  it("rejects path traversal, encoded dots, absolute paths, and arbitrary GCS prefixes", () => {
    const maliciousInputs: string[][] = [
      ["..", "secret.jpg"],
      ["catalog-images", "..", "secret.jpg"],
      ["catalog-images", "%2e%2e", "secret.jpg"],
      ["/etc/passwd"],
      ["iceberg-warehouse", "order_history.parquet"],
      ["staging", "catalog_v1.parquet"],
      ["catalog-images", "nested", "sub", "9843211.jpg"],
      ["catalog-images", "script.sh"],
      ["catalog-images", "bad\u0000name.jpg"],
    ];

    for (const segs of maliciousInputs) {
      const check = validateGcsImageKey(segs);
      expect(check.valid).toBe(false);
    }
  });

  it("returns HTTP 400 from /api/images/[...key] route handler for disallowed paths", async () => {
    const req = new NextRequest("http://localhost:3000/api/images/../secret");
    const resp = await imageProxyGet(req, {
      params: Promise.resolve({ key: ["..", "secret"] }),
    });
    expect(resp.status).toBe(400);
    expect(resp.headers.get("cache-control")).toContain("no-store");

    const resp2 = await imageProxyGet(req, {
      params: Promise.resolve({ key: ["iceberg-warehouse", "orders.jpg"] }),
    });
    expect(resp2.status).toBe(400);
  });
});

describe("Backend OIDC Proxy Path Allowlist", () => {
  it("allows only /api/health, /api/healthz, and /api/v1/*", () => {
    expect(validateBackendProxyPath(["health"])).toEqual({
      valid: true,
      upstreamPath: "/health",
    });
    expect(validateBackendProxyPath(["healthz"])).toEqual({
      valid: true,
      upstreamPath: "/healthz",
    });
    expect(validateBackendProxyPath(["v1", "search", "combo"])).toEqual({
      valid: true,
      upstreamPath: "/api/v1/search/combo",
    });
    expect(validateBackendProxyPath(["v1", "iceberg", "radar"])).toEqual({
      valid: true,
      upstreamPath: "/api/v1/iceberg/radar",
    });

    expect(validateBackendProxyPath(["secret"]).valid).toBe(false);
    expect(validateBackendProxyPath(["v1", "..", "admin"]).valid).toBe(false);
    expect(validateBackendProxyPath(["http://evil.com"]).valid).toBe(false);
  });

  it("returns HTTP 400 with no-store for blocked backend paths", async () => {
    const req = new NextRequest("http://localhost:3000/api/secret");
    const resp = await backendProxyGet(req, {
      params: Promise.resolve({ path: ["secret"] }),
    });
    expect(resp.status).toBe(400);
    expect(resp.headers.get("cache-control")).toContain("no-store");
  });
});
