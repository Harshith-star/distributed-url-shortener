import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  // The API only accepts browser origins listed in CORS_ORIGINS.
  server: { port: 3001, strictPort: true },
  test: { environment: "jsdom", environmentOptions: { jsdom: { url: "http://localhost:3001" } } },
});
