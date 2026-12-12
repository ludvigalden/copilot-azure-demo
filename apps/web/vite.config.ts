import react from "@vitejs/plugin-react"
import { configDefaults, defineConfig } from "vitest/config"

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": "http://localhost:5080",
    },
  },
  test: {
    // The Playwright end-to-end specs run with `npm run e2e`, not vitest.
    exclude: [...configDefaults.exclude, "e2e/**"],
  },
})
