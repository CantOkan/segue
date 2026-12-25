import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const APP = "http://127.0.0.1:8321";
const DEV = "http://127.0.0.1:5173";

export default defineConfig({
  plugins: [react()],
  build: {
    // The Content-Security-Policy of the app allows no fonts from data: addresses.
    assetsInlineLimit: 0,
  },
  // Signing in needs the built app: Spotify and Google send people back to port 8321, which serves
  // what "npm run build" made, not this server.
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": {
        target: APP,
        changeOrigin: true, // the app only answers to its own address
        configure: (proxy) => {
          proxy.on("proxyReq", (proxied, request) => {
            // Only this server's own pages may write. Any other origin goes through as it is, so
            // that the app refuses it.
            if (request.headers.origin === DEV) proxied.setHeader("origin", APP);
          });
        },
      },
    },
  },
  test: {
    include: ["src/**/*.test.{ts,tsx}"], // those in e2e belong to Playwright
    environment: "jsdom",
    environmentOptions: { jsdom: { url: `${APP}/` } },
    setupFiles: ["src/test/setup.ts"],
  },
});
