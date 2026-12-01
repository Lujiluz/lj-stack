import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    environment: "node",
    include: ["**/*.test.{ts,tsx,js,jsx,mts,cts}"],
    exclude: ["node_modules/**", ".next/**", "dist/**"],
    coverage: { provider: "v8" },
  },
});
