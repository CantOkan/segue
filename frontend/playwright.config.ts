import { defineConfig } from "@playwright/test";

const APP = "http://127.0.0.1:8321";

// "npm run test:e2e" builds the interface first: these tests see what is in dist.
export default defineConfig({
  testDir: "e2e",
  workers: 1, // the app has one move
  timeout: 60_000,
  expect: { timeout: 15_000 }, // a day of a move takes some seconds
  forbidOnly: process.env.CI !== undefined,
  reporter: "list",
  use: {
    baseURL: APP,
    actionTimeout: 15_000,
    locale: "en-GB",
    trace: "retain-on-failure",
    launchOptions: {
      // Whatever a page asks for, this browser finds no other computer than this one.
      args: ["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
    },
  },
  projects: [
    // YouTube's day begins at 11:05 there, in the middle of a day of the shelf.
    { name: "istanbul", use: { timezoneId: "Europe/Istanbul" } },
    // And here at five past midnight.
    {
      name: "los-angeles",
      use: { timezoneId: "America/Los_Angeles", locale: "en-US" },
      grep: /the whole move/,
    },
  ],
  webServer: {
    command: "uv run python -m tests.e2e_app",
    cwd: "../backend",
    url: `${APP}/api/health`,
    reuseExistingServer: false, // on this port that can be somebody's real move
    gracefulShutdown: { signal: "SIGTERM", timeout: 10_000 }, // it deletes its data then
  },
});
