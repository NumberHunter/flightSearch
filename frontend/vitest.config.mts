import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["src/**/*.test.ts"],
    // A zone far from the airports', to catch times shown in the browser's zone.
    env: { TZ: "America/Los_Angeles" },
  },
});
