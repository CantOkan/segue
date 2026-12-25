import { defineConfig } from "@playwright/test";
import tests from "./playwright.config";

// "npm run pictures" takes the pictures of the README anew. The tests do not.
export default defineConfig({
  ...tests,
  testDir: "pictures",
  projects: [{ name: "pictures", use: { timezoneId: "Europe/Istanbul" } }],
});
