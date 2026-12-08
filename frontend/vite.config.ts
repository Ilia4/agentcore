import { defineConfig } from "vitest/config";

const target = process.env.AGENTCORE_DEV_API ?? "http://127.0.0.1:8000";

export default defineConfig({
  server: {
    proxy: { "/api": target, "/health": target },
  },
  test: { environment: "jsdom" },
});
