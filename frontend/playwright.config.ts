import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 45_000,
  retries: 0,
  use: {
    baseURL: process.env.BREAKWEFT_UI_URL || "http://127.0.0.1:5173",
    headless: true,
  },
  reporter: [["list"]],
});
