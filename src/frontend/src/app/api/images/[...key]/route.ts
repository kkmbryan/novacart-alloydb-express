import { Storage } from "@google-cloud/storage";
import { NextRequest, NextResponse } from "next/server";
import { enforceAppAuthApi } from "@/lib/appAuth";
import { validateGcsImageKey } from "@/lib/imageSecurity";

export const dynamic = "force-dynamic";
export const runtime = "nodejs";

let storageClient: Storage | null = null;

function getStorageClient(): Storage {
  if (!storageClient) {
    const projectId = process.env.GCP_PROJECT_ID?.trim();
    storageClient = new Storage(projectId ? { projectId } : undefined);
  }
  return storageClient;
}

/**
 * Dynamic private GCS image streamer (/api/images/[...key]).
 *
 * Strictly serves ONLY `catalog-images/*` and `demo-query-photos/*` from the
 * private GCS bucket configured via runtime `process.env.GCS_BUCKET_NAME`.
 */
export async function GET(
  request: NextRequest,
  context: { params: Promise<{ key: string[] }> }
): Promise<NextResponse> {
  const authError = await enforceAppAuthApi(request);
  if (authError) {
    return authError;
  }

  const { key: rawSegments } = await context.params;
  const validation = validateGcsImageKey(rawSegments);
  if (!validation.valid || !validation.key || !validation.contentType) {
    return NextResponse.json(
      {
        error: "INVALID_IMAGE_KEY",
        message: validation.reason ?? "Invalid image key.",
      },
      {
        status: 400,
        headers: {
          "Cache-Control": "no-store",
        },
      }
    );
  }

  const bucketName = process.env.GCS_BUCKET_NAME?.trim();
  if (!bucketName) {
    return NextResponse.json(
      {
        error: "GCS_BUCKET_NOT_CONFIGURED",
        message: "GCS_BUCKET_NAME runtime environment variable is not set.",
      },
      { status: 500, headers: { "Cache-Control": "no-store" } }
    );
  }

  try {
    const bucket = getStorageClient().bucket(bucketName);
    const file = bucket.file(validation.key);
    const [contents] = await file.download();

    return new NextResponse(new Uint8Array(contents), {
      status: 200,
      headers: {
        "Content-Type": validation.contentType,
        "Content-Length": String(contents.byteLength),
        "Cache-Control": "private, max-age=86400, immutable",
        "X-Content-Type-Options": "nosniff",
      },
    });
  } catch (err: unknown) {
    const code =
      typeof err === "object" && err !== null && "code" in err
        ? Number((err as { code?: number | string }).code)
        : 500;
    if (code === 404) {
      return NextResponse.json(
        {
          error: "IMAGE_NOT_FOUND",
          message: `Image '${validation.key}' not found in bucket.`,
        },
        { status: 404, headers: { "Cache-Control": "no-store" } }
      );
    }

    const message =
      err instanceof Error ? err.message : "Failed to stream image from GCS.";
    console.error("[image-proxy] GCS download error:", {
      key: validation.key,
      code,
      message,
    });
    return NextResponse.json(
      { error: "GCS_STREAM_ERROR", message },
      { status: 502, headers: { "Cache-Control": "no-store" } }
    );
  }
}
