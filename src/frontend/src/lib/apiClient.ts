import type {
  CatalogFacetsResponse,
  CatalogStudioRequest,
  CatalogStudioResponse,
  ChaosConfigResponse,
  ChaosMode,
  CirMode,
  ComboSearchRequest,
  ComboSearchResponse,
  DemoScenariosResponse,
  ExplainRequest,
  ExplainResponse,
  ExpressTelemetryResponse,
  FlashSaleRequest,
  FlashSaleResponse,
  HealthResponse,
  IcebergRadarResponse,
  ImageCirSearchResponse,
  PresetQueryPhotosResponse,
  ProductDetailResponse,
  ProductIcebergAnalyticsResponse,
  ProductReviewPulseResponse,
  RecallRequest,
  RecallResponse,
  SmartBatchBenchmarkRequest,
  SmartBatchBenchmarkResponse,
  SmartCompareRequest,
  SmartCompareResponse,
  TextSearchRequest,
  TextSearchResponse,
} from "./types";

export class ApiClientError extends Error {
  status: number;
  detail: unknown;

  constructor(message: string, status: number, detail?: unknown) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.detail = detail;
  }
}

async function parseJsonOrThrow<T>(resp: Response): Promise<T> {
  const text = await resp.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = { raw: text };
    }
  }
  if (!resp.ok) {
    const detail =
      typeof parsed === "object" && parsed !== null && "detail" in parsed
        ? (parsed as { detail: unknown }).detail
        : parsed;
    const msg =
      typeof detail === "string"
        ? detail
        : typeof detail === "object" &&
            detail !== null &&
            "message" in detail &&
            typeof (detail as { message: unknown }).message === "string"
          ? (detail as { message: string }).message
          : `API request failed with HTTP ${resp.status}`;
    throw new ApiClientError(msg, resp.status, detail);
  }
  return parsed as T;
}

export async function fetchHealth(
  signal?: AbortSignal
): Promise<HealthResponse> {
  const resp = await fetch("/api/v1/health", {
    method: "GET",
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<HealthResponse>(resp);
}

export async function fetchCatalogFacets(
  signal?: AbortSignal
): Promise<CatalogFacetsResponse> {
  const resp = await fetch("/api/v1/catalog/facets", {
    method: "GET",
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<CatalogFacetsResponse>(resp);
}

export async function fetchPresetPhotos(
  signal?: AbortSignal
): Promise<PresetQueryPhotosResponse> {
  const resp = await fetch("/api/v1/presets/query-photos", {
    method: "GET",
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<PresetQueryPhotosResponse>(resp);
}

export async function fetchDemoScenarios(
  signal?: AbortSignal
): Promise<DemoScenariosResponse> {
  const resp = await fetch("/api/v1/presets/demo-scenarios", {
    method: "GET",
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<DemoScenariosResponse>(resp);
}

export async function fetchProductDetail(
  productId: number,
  signal?: AbortSignal
): Promise<ProductDetailResponse> {
  const resp = await fetch(
    `/api/v1/products/${encodeURIComponent(String(productId))}`,
    {
      method: "GET",
      cache: "no-store",
      signal,
    }
  );
  return parseJsonOrThrow<ProductDetailResponse>(resp);
}

export async function fetchProductIcebergAnalytics(
  productId: number,
  signal?: AbortSignal
): Promise<ProductIcebergAnalyticsResponse> {
  const resp = await fetch(
    `/api/v1/products/${encodeURIComponent(String(productId))}/iceberg-analytics`,
    {
      method: "GET",
      cache: "no-store",
      signal,
    }
  );
  return parseJsonOrThrow<ProductIcebergAnalyticsResponse>(resp);
}

export async function fetchProductReviewPulse(
  productId: number,
  signal?: AbortSignal
): Promise<ProductReviewPulseResponse> {
  const resp = await fetch(
    `/api/v1/products/${encodeURIComponent(String(productId))}/review-pulse`,
    {
      method: "GET",
      cache: "no-store",
      signal,
    }
  );
  return parseJsonOrThrow<ProductReviewPulseResponse>(resp);
}

export async function searchText(
  payload: TextSearchRequest,
  signal?: AbortSignal
): Promise<TextSearchResponse> {
  const body: TextSearchRequest = {
    ...payload,
    lexical_mode: payload.lexical_mode ?? "bm25",
  };
  const resp = await fetch("/api/v1/search/text", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<TextSearchResponse>(resp);
}

export async function searchPage(
  params: {
    pool_key: string;
    page: number;
    page_size?: number;
  },
  signal?: AbortSignal
): Promise<TextSearchResponse> {
  const qs = new URLSearchParams({
    pool_key: params.pool_key,
    page: String(params.page),
    page_size: String(params.page_size ?? 20),
  });
  const resp = await fetch(`/api/v1/search/page?${qs.toString()}`, {
    method: "GET",
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<TextSearchResponse>(resp);
}

export async function searchCombo(
  payload: ComboSearchRequest,
  signal?: AbortSignal
): Promise<ComboSearchResponse> {
  const resp = await fetch("/api/v1/search/combo", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ...payload,
      smart_batching: payload.smart_batching ?? true,
      top_k: payload.top_k ?? 5,
    }),
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<ComboSearchResponse>(resp);
}

export async function searchImageCir(
  params: {
    file?: File | null;
    preset_photo_key?: string | null;
    modifier_text?: string;
    cir_mode?: CirMode;
    l1_category_override?: number | null;
    alpha?: number;
    in_stock_only?: boolean;
  },
  signal?: AbortSignal
): Promise<ImageCirSearchResponse> {
  if (params.file) {
    const form = new FormData();
    form.append("file", params.file);
    if (params.modifier_text) form.append("modifier_text", params.modifier_text);
    form.append("cir_mode", params.cir_mode ?? "dual_track");
    if (
      params.l1_category_override !== null &&
      params.l1_category_override !== undefined
    ) {
      form.append("l1_category_override", String(params.l1_category_override));
    }
    form.append("alpha", String(params.alpha ?? 0.2));
    form.append("in_stock_only", String(Boolean(params.in_stock_only)));

    const resp = await fetch("/api/v1/search/image-cir", {
      method: "POST",
      body: form,
      cache: "no-store",
      signal,
    });
    return parseJsonOrThrow<ImageCirSearchResponse>(resp);
  }

  const resp = await fetch("/api/v1/search/image-cir", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      preset_photo_key: params.preset_photo_key,
      modifier_text: params.modifier_text ?? "",
      cir_mode: params.cir_mode ?? "dual_track",
      l1_category_override: params.l1_category_override ?? null,
      alpha: params.alpha ?? 0.2,
      in_stock_only: Boolean(params.in_stock_only),
    }),
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<ImageCirSearchResponse>(resp);
}

export async function fetchLakehouseRadar(
  params?: {
    l1_category_id?: number | null;
    low_stock_threshold?: number;
    limit?: number;
  },
  signal?: AbortSignal
): Promise<IcebergRadarResponse> {
  const qs = new URLSearchParams();
  if (params?.l1_category_id) {
    qs.set("l1_category_id", String(params.l1_category_id));
  }
  if (params?.low_stock_threshold) {
    qs.set("low_stock_threshold", String(params.low_stock_threshold));
  }
  if (params?.limit) {
    qs.set("limit", String(params.limit));
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  const resp = await fetch(`/api/v1/iceberg/radar${suffix}`, {
    method: "GET",
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<IcebergRadarResponse>(resp);
}

export async function runCatalogStudio(
  payload: CatalogStudioRequest,
  signal?: AbortSignal
): Promise<CatalogStudioResponse> {
  const resp = await fetch("/api/v1/ai/catalog-studio", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<CatalogStudioResponse>(resp);
}

export async function runSmartBatchBenchmark(
  payload: SmartBatchBenchmarkRequest,
  signal?: AbortSignal
): Promise<SmartBatchBenchmarkResponse> {
  const resp = await fetch("/api/v1/ai/smart-batch-benchmark", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<SmartBatchBenchmarkResponse>(resp);
}

export async function runSmartCompare(
  payload: SmartCompareRequest,
  signal?: AbortSignal
): Promise<SmartCompareResponse> {
  const resp = await fetch("/api/v1/ai/compare", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<SmartCompareResponse>(resp);
}

export async function fetchExpressTelemetry(
  signal?: AbortSignal
): Promise<ExpressTelemetryResponse> {
  const resp = await fetch("/api/v1/diagnostics/express-telemetry", {
    method: "GET",
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<ExpressTelemetryResponse>(resp);
}

export async function mutateFlashSale(
  payload: FlashSaleRequest,
  signal?: AbortSignal
): Promise<FlashSaleResponse> {
  const resp = await fetch("/api/v1/demo/flash-sale", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<FlashSaleResponse>(resp);
}

export async function resetFlashSale(
  productId = 9843211,
  signal?: AbortSignal
): Promise<FlashSaleResponse> {
  const resp = await fetch(
    `/api/v1/demo/flash-sale/reset?product_id=${encodeURIComponent(String(productId))}`,
    {
      method: "POST",
      cache: "no-store",
      signal,
    }
  );
  return parseJsonOrThrow<FlashSaleResponse>(resp);
}

export async function setChaosMode(
  chaosMode: ChaosMode,
  signal?: AbortSignal
): Promise<ChaosConfigResponse> {
  const resp = await fetch("/api/v1/demo/chaos", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ chaos_mode: chaosMode }),
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<ChaosConfigResponse>(resp);
}

export async function runExplainDiagnostics(
  payload: ExplainRequest,
  signal?: AbortSignal
): Promise<ExplainResponse> {
  const resp = await fetch("/api/v1/diagnostics/explain", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<ExplainResponse>(resp);
}

export async function runRecallDiagnostics(
  payload: RecallRequest,
  signal?: AbortSignal
): Promise<RecallResponse> {
  const resp = await fetch("/api/v1/diagnostics/recall", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    cache: "no-store",
    signal,
  });
  return parseJsonOrThrow<RecallResponse>(resp);
}
