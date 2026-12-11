import path from "node:path";
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vitest/config";

const repoRoot = path.resolve(__dirname, "../..");
const testsDir = path.resolve(repoRoot, "tests/frontend");
const frontendAnchor = path.resolve(__dirname, "package.json");

/**
 * Allows unit tests living in `<repo>/tests/frontend` to resolve dependencies
 * installed in `<repo>/src/frontend/node_modules` cleanly without symlinks.
 */
function resolveExternalTestsDeps(): Plugin {
  return {
    name: "resolve-external-tests-deps",
    async resolveId(source, importer, options) {
      if (
        importer &&
        importer.startsWith(testsDir) &&
        !source.startsWith(".") &&
        !source.startsWith("/") &&
        !source.startsWith("@/")
      ) {
        return this.resolve(source, frontendAnchor, {
          ...options,
          skipSelf: true,
        });
      }
      return null;
    },
  };
}

export default defineConfig({
  plugins: [resolveExternalTestsDeps(), react()],
  server: {
    fs: {
      allow: [repoRoot],
    },
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: [path.resolve(testsDir, "setup.ts")],
    include: [path.resolve(testsDir, "**/*.{test,spec}.{ts,tsx}")],
    css: false,
  },
});
