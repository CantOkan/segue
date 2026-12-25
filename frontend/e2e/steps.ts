// What a person does on the way through a move.

import { type Locator, type Page, expect } from "@playwright/test";
import { todayIsDone } from "./segue";

/** The keys that the fakes know. */
export const SPOTIFY_ID = "spotify-test-client";
export const GOOGLE_ID = "google-test-client.apps.example";
export const GOOGLE_SECRET = "google-test-secret";

export const heading = (page: Page) => page.getByRole("heading", { level: 1 });

/** From the first page to the choice. */
export async function setUp(page: Page): Promise<void> {
  await page.goto("/");
  await expect(heading(page)).toHaveText("Connect Spotify and Google");
  const spotify = page.getByRole("region", { name: "Spotify" });
  await spotify.getByLabel("Client ID").fill(SPOTIFY_ID);
  await spotify.getByRole("button", { name: "Connect Spotify" }).click();
  await expect(heading(page)).toHaveText("Now connect Google");
  const google = page.getByRole("region", { name: "Google" });
  await google.getByLabel("Client ID").fill(GOOGLE_ID);
  await google.getByRole("textbox", { name: "Client secret" }).fill(GOOGLE_SECRET);
  await google.getByRole("button", { name: "Connect Google" }).click();
  await expect(heading(page)).toHaveText("Both accounts are connected");
  await page.getByRole("button", { name: "Read my Spotify library" }).click();
  await expect(heading(page)).toHaveText("Choose what to move");
}

/** Pastes a link to a video that is not on YouTube, until the field says so. */
export async function pasteWrongLink(page: Page, field: Locator): Promise<void> {
  await field.fill("https://youtu.be/not-a-video");
  await page.getByRole("button", { name: "Use this match" }).click();
  await expect(field).toHaveAttribute("aria-invalid", "true");
  // Its hint describes it too, but from the start.
  await expect(field).toHaveAccessibleDescription(
    /^This video can't be played or has been removed\./,
  );
}

/** From the first page of the test to the last one before the start. */
export async function passTheTest(page: Page): Promise<void> {
  await page.getByRole("button", { name: /^Like 5 songs.* on YouTube$/ }).click();
  await expect(heading(page)).toHaveText("Did these songs appear in YouTube Music?");
  await page.getByRole("button", { name: "Yes, they’re there" }).click();
  await expect(heading(page)).toHaveText("Read this before you start");
}

/** Until the move waits for the next day, or has ended.
 *
 * The board comes first: the heading alone can still be that of the day before. */
export async function dayIsOver(page: Page): Promise<"waiting" | "finished"> {
  const waiting = page.getByRole("heading", {
    level: 1,
    name: /^Today’s songs are done\. The next/,
  });
  const finished = page.getByRole("heading", { level: 1, name: /in YouTube Music\.$/ });
  await expect(todayIsDone(page).or(finished)).toBeVisible({ timeout: 40_000 });
  await expect(waiting.or(finished)).toBeVisible();
  return (await waiting.isVisible()) ? "waiting" : "finished";
}
