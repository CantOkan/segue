// What goes wrong during a move, and that nothing is lost or added twice because of it.

import { expect, test } from "./segue";
import { heading, pasteWrongLink } from "./steps";

const TODAY_IS_DONE = "Today’s songs are done. The next 18 start at 11:05.";

test("an expired Google sign-in stops the move until the user signs in again", async ({
  page,
  segue,
}) => {
  const spotify = await segue.reset({ library: "modest", scene: "first_day" });
  await page.goto("/");
  await expect(heading(page)).toHaveText("Today’s songs are moving.");
  await segue.endGoogleAccess();
  await segue.goOn();
  await expect(heading(page)).toHaveText("Sign in to Google again to continue.");
  const before = await segue.youtube();
  expect(before.likes_sent.length).toBeLessThan(spotify.likes.length);

  await page.getByRole("link", { name: "Sign in to Google again" }).click();
  await expect(heading(page)).toHaveText("Access to Google has ended");
  await page.getByRole("button", { name: "Connect Google" }).click(); // it still has the keys
  await expect(heading(page)).toHaveText("Both accounts are connected");
  await page.getByRole("link", { name: "Back to the move" }).click();
  await expect(page.getByText("You’re signed in to Google again.")).toBeVisible();
  await page.getByRole("button", { name: "Resume" }).click();

  await expect(heading(page)).toHaveText("All 30 songs are in YouTube Music.");
  expect((await segue.youtube()).likes_sent).toEqual(spotify.likes);
});

test("a removed video is replaced by the one behind a pasted link", async ({ page, segue }) => {
  const spotify = await segue.reset({ library: "modest", scene: "ready" });
  await segue.failNext("videos.rate", 404, "videoNotFound");
  await page.goto("/start");
  await page.getByRole("button", { name: "Like 25 songs on Jane Doe" }).click();
  await expect(heading(page)).toHaveText("29 of 30 songs are in YouTube Music.");
  await expect(page.getByRole("heading", { name: "Keep Spotify Premium for now:" })).toBeVisible();

  await page.getByRole("link", { name: "Retry or choose another video" }).click();
  const [title = ""] = (spotify.likes[5] ?? "").split(" by ");
  const song = page.getByRole("listitem").filter({ hasText: title });
  await expect(song).toContainText("Removed from YouTube.");
  await song.getByRole("button", { name: /^Choose another (match|video)/ }).click();
  const link = page.getByRole("textbox", { name: "Paste a YouTube link" });
  await pasteWrongLink(page, link);
  await link.fill("https://youtu.be/right-video");
  await page.getByRole("button", { name: "Use this match" }).click();

  await expect(heading(page)).toHaveText("Nothing needs you right now.");
  await page.getByRole("link", { name: "Segue", exact: true }).click();
  await expect(heading(page)).toHaveText("All 30 songs are in YouTube Music.");
  const others = spotify.likes.filter((_, place) => place !== 5);
  expect((await segue.youtube()).likes).toEqual([
    ...others,
    "The one that was meant by Harbour Records",
  ]);
});

test("a used-up allowance only makes the move longer", async ({ page, segue }) => {
  const spotify = await segue.reset({ library: "modest", scene: "ready", searches: 12 });
  await page.goto("/start");
  await expect(page.getByText("This will take one day.")).toBeVisible(); // Segue cannot know
  await page.getByRole("button", { name: "Like 25 songs on Jane Doe" }).click();

  await expect(heading(page)).toHaveText(TODAY_IS_DONE);
  await expect(page.getByText("12 of 30 songs moved.")).toBeVisible();
  expect((await segue.youtube()).likes_sent).toEqual(spotify.likes.slice(0, 12));
  await segue.nextDay();
  await expect(heading(page)).toHaveText("Today’s songs are done. The next 6 start at 11:05.");
  await segue.nextDay();
  await expect(heading(page)).toHaveText("All 30 songs are in YouTube Music.");
  await expect(page.getByText(/^On Wed 13 Jan at 11:05, Segue read Spotify/)).toBeVisible();
  expect((await segue.youtube()).likes_sent).toEqual(spotify.likes);
});

test("a missed day makes the move a day longer", async ({ page, segue }) => {
  const spotify = await segue.reset({ library: "modest", scene: "ready", searches: 12 });
  await page.goto("/start");
  await page.getByRole("button", { name: "Like 25 songs on Jane Doe" }).click();
  await expect(heading(page)).toHaveText(TODAY_IS_DONE);
  await expect(page.getByText("Expected to finish on Tue 12 Jan.")).toBeVisible();

  await segue.nextDay({ days: 2, wasClosed: true });
  await expect(heading(page)).toHaveText("Today’s songs are done. The next 6 start at 11:05.");
  await expect(page.getByText("Expected to finish on Thu 14 Jan.")).toBeVisible();
  // The day without Segue has no board of its own.
  await expect(page.getByRole("heading", { name: "Mon 11 Jan" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Tue 12 Jan" })).toHaveCount(0);

  await segue.nextDay();
  await expect(heading(page)).toHaveText("All 30 songs are in YouTube Music.");
  await expect(page.getByText(/^On Thu 14 Jan at 11:05, Segue read Spotify/)).toBeVisible();
  expect((await segue.youtube()).likes_sent).toEqual(spotify.likes);
});

test("a check after Spotify was cancelled takes nothing back", async ({ page, segue }) => {
  await segue.reset({ library: "modest", scene: "finished" });
  await page.goto("/");
  const canCancel = page.getByRole("heading", { name: "You can cancel Spotify Premium now." });
  await expect(canCancel).toBeVisible();
  await segue.endPremium();
  await segue.nextDay({ days: 3 });
  await page.getByRole("button", { name: "Check again" }).click();
  await expect(
    page.getByText(
      /^Segue last read all of Spotify on Mon 11 Jan at 15:\d\d\. It could not read it again on Thu 14 Jan, so it doesn’t know about songs you added there in between\. On Thu 14 Jan at 11:05, it compared YouTube/,
    ),
  ).toBeVisible();
  await expect(heading(page)).toHaveText("All 30 songs are in YouTube Music.");
  await expect(canCancel).toBeVisible();
});
