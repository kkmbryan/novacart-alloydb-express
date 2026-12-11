import type { NextConfig } from "next";

/**
 * Next.js configuration for NovaCart AlloyDB Express frontend.
 *
 * CRITICAL: ZERO build-time rewrites() to BACKEND_URL.
 * All backend API proxying (/api/[...path]) and private GCS image streaming
 * (/api/images/[...key]) execute dynamically at runtime in App Router Route Handlers.
 */
const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  images: {
    unoptimized: true,
  },
};

export default nextConfig;
