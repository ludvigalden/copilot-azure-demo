import { defineConfig, devices } from "@playwright/test"

// End-to-end tests of the built SPA against the real API on its stand-ins
// (ADR 0003): the deterministic model, the local search and Azurite.
// `npm run e2e` builds nothing itself; CI builds dist/ first.
const port = Number(process.env.E2E_PORT ?? 5180)
// The API's Development ticket store is Azurite's table endpoint on 10002.
const tablePort = 10002

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "desktop",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 900 } },
    },
  ],
  webServer: [
    {
      command: `npx --yes azurite@3 azurite-table --inMemoryPersistence --disableTelemetry --tableHost 127.0.0.1 --tablePort ${tablePort}`,
      port: tablePort,
      reuseExistingServer: !process.env.CI,
    },
    {
      command: "uv run --locked --project ../../services/api python -m itsupport",
      url: `http://127.0.0.1:${port}/health`,
      reuseExistingServer: !process.env.CI,
      env: {
        APP_ENVIRONMENT: "Development",
        HOST: "127.0.0.1",
        PORT: String(port),
        STATIC_DIR: `${import.meta.dirname}/dist`,
        STANDIN_STREAM_DELAY_MS: "15",
        RateLimit__PermitLimit: "1000",
      },
    },
  ],
})
