import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// During development the board runs on Vite's port and talks to the Python
// server through this proxy, so the browser never makes a cross-origin call.
const backend = process.env.AGENTHUB_BACKEND ?? "http://127.0.0.1:8787";

export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": backend, "/mcp": backend } },
});
