import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
    include: ["**/*.test.{ts,tsx,js,jsx,mts,cts}"],
    exclude: ["node_modules/**", ".next/**", "dist/**"],
    coverage: { provider: "v8" },
  },
});
