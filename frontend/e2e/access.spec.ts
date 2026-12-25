import { type Page } from "@playwright/test";
import { tabAndPress, tabAndType, tabTo } from "./keyboard";
import { checkLooks } from "./looks";
import { type Segue, expect, test } from "./segue";
import { GOOGLE_ID, GOOGLE_SECRET, SPOTIFY_ID, heading, pasteWrongLink } from "./steps";

/** One stop on the way of a test: what to do there, and the heading of the screen that follows. */
interface Stop {
  name: string;
  go: (page: Page, segue: Segue) => Promise<unknown>;
  title: string | RegExp;
}

interface Way {
  start: Parameters<Segue["reset"]>[0];
  stops: Stop[];
}

const to = (address: string) => (page: Page) => page.goto(address);
const press = (name: string | RegExp) => (page: Page) =>
  page.getByRole("main").getByRole("button", { name }).click();

const MANY = "14 songs need your choice, 3 could not be moved";

const WAYS: Record<string, Way> = {
  "from the first page to the choice": {
    start: { library: "typical" },
    stops: [
      { name: "welcome", go: to("/"), title: "Connect Spotify and Google" },
      {
        name: "Google keys",
        go: async (page) => {
          const spotify = page.getByRole("region", { name: "Spotify" });
          await spotify.getByLabel("Client ID").fill(SPOTIFY_ID);
          await spotify.getByRole("button", { name: "Connect Spotify" }).click();
        },
        title: "Now connect Google",
      },
      {
        name: "both connected",
        go: async (page) => {
          const google = page.getByRole("region", { name: "Google" });
          await google.getByLabel("Client ID").fill(GOOGLE_ID);
          await google.getByRole("textbox", { name: "Client secret" }).fill(GOOGLE_SECRET);
          await google.getByRole("button", { name: "Connect Google" }).click();
        },
        title: "Both accounts are connected",
      },
      { name: "choose", go: press("Read my Spotify library"), title: "Choose what to move" },
      { name: "before the test", go: press("Test with 5 songs"), title: "Test with 5 songs first" },
    ],
  },
  "the test while it runs": {
    start: { library: "modest", scene: "testing" },
    stops: [{ name: "test runs", go: to("/"), title: "Adding the test songs to YouTube" }],
  },
  "the test and its answer": {
    start: { library: "modest", scene: "test_check" },
    stops: [
      { name: "test check", go: to("/"), title: "Did these songs appear in YouTube Music?" },
      { name: "after no", go: press("No"), title: "The songs didn’t appear" },
    ],
  },
  "a test in vain": {
    start: { library: "few", scene: "test_in_vain" },
    stops: [{ name: "test failed", go: to("/"), title: "None of these songs could be added" }],
  },
  "start and consent": {
    start: { library: "whole", scene: "ready" },
    stops: [{ name: "start", go: to("/"), title: "Read this before you start" }],
  },
  "the shelf on day 1": {
    start: { library: "unsure", scene: "first_day" },
    stops: [
      { name: "day 1", go: to("/"), title: "Today’s songs are moving." },
      {
        name: "as a list",
        go: async (page) => {
          await press("Show as a list")(page);
          await expect(page.getByRole("listbox")).toHaveCount(0); // that is what a board is
          await expect(page.getByRole("button", { name: "Show as a shelf" })).toBeVisible();
        },
        title: "Today’s songs are moving.",
      },
      { name: "paused", go: press("Pause"), title: "The move is paused." },
    ],
  },
  "the shelf on day 10, and the pages beside it": {
    start: { library: "typical", scene: "tenth_day" },
    stops: [
      {
        name: "day 10",
        go: async (page) => {
          await page.goto("/");
          await expect(page.getByRole("heading", { name: "Sat 2 Jan" })).toBeVisible();
        },
        title: "Today’s songs are moving.",
      },
      { name: "by hand", go: to("/by-hand"), title: /to add yourself$/ },
      { name: "settings", go: to("/settings"), title: "Segue is signed in to Spotify and Google" },
      { name: "privacy", go: to("/privacy"), title: "Your data stays on this computer" },
      { name: "an unknown address", go: to("/no-such-page"), title: "Today’s songs are moving." },
    ],
  },
  "the shelf without access to Google": {
    start: { library: "modest", scene: "signed_out" },
    stops: [
      { name: "signed out", go: to("/"), title: "Sign in to Google again to continue." },
      { name: "sign in again", go: to("/setup"), title: "Access to Google has ended" },
    ],
  },
  "the shelf during the final check": {
    start: { library: "modest", scene: "checking" },
    stops: [{ name: "checking", go: to("/"), title: "Checking that everything arrived." }],
  },
  "a day that is done, and many songs that need the user": {
    start: { library: "unsure", scene: "needs_you" },
    stops: [
      { name: "waiting", go: to("/"), title: /^Today’s songs are done\. The next \d+ start at/ },
      { name: "needs you: many", go: to("/needs-you"), title: MANY },
      {
        name: "needs you: a song with videos",
        go: async (page) => {
          await press(/^Live at the Harbour Arena/)(page);
          await expect(page.getByRole("radio")).toHaveCount(3);
        },
        title: MANY,
      },
      {
        name: "needs you: a refused link",
        go: async (page) => {
          await page.getByRole("radio", { name: "Paste a YouTube link" }).check();
          await pasteWrongLink(page, page.getByRole("textbox", { name: "YouTube link" }));
        },
        title: MANY,
      },
    ],
  },
  "the end with one song left": {
    start: { library: "small", scene: "one_left" },
    stops: [
      { name: "finished, one left", go: to("/"), title: "3 of 4 songs are in YouTube Music." },
      { name: "needs you: one", go: to("/needs-you"), title: "1 song needs your choice" },
    ],
  },
  "the end with everything moved": {
    start: { library: "whole", scene: "finished" },
    stops: [
      { name: "finished", go: to("/"), title: "All 270 songs are in YouTube Music." },
      { name: "needs you: none", go: to("/needs-you"), title: "Nothing needs you right now." },
      {
        name: "the question before the clean-up",
        go: async (page) => {
          await page.goto("/finished");
          await press("Remove access and data")(page);
          await expect(page.getByRole("dialog")).toBeVisible();
        },
        title: "All 270 songs are in YouTube Music.",
      },
    ],
  },
  "the end without the last check": {
    start: { library: "small", scene: "finished_unchecked" },
    stops: [
      {
        name: "finished, unchecked",
        go: async (page) => {
          await page.goto("/");
          await expect(page.getByText("Spotify was not read again.")).toBeVisible();
        },
        title: "All 4 songs are in YouTube Music.",
      },
    ],
  },
  "after the clean-up": {
    start: { library: "unsure", scene: "cleaned_up" },
    stops: [
      { name: "cleaned up", go: to("/"), title: "99 of 120 songs are in YouTube Music." },
      {
        name: "settings after it",
        go: to("/settings"),
        title: "Segue is signed out of Spotify and Google",
      },
      { name: "by hand after it", go: to("/by-hand"), title: "21 songs to add yourself" },
    ],
  },
  "Segue does not answer": {
    start: {},
    stops: [
      {
        name: "can't be reached",
        go: async (page) => {
          await page.route("**/api/**", (route) => route.abort());
          await page.goto("/");
          await expect(page.getByText(/^Segue isn’t running\./)).toBeVisible();
        },
        title: "Your move can’t be shown",
      },
    ],
  },
};

for (const [name, { start, stops }] of Object.entries(WAYS)) {
  test(`every screen: ${name}`, async ({ page, segue }) => {
    test.setTimeout(120_000);
    await segue.reset(start);
    for (const stop of stops) {
      await stop.go(page, segue);
      await expect(heading(page)).toHaveText(stop.title);
      await checkLooks(page, stop.name);
    }
  });
}

/** Songs that slide into place, and a spine that opens. */
async function motionOfTheShelf(page: Page, segue: Segue): Promise<string[]> {
  await segue.reset({ library: "modest", scene: "first_day" });
  await page.goto("/");
  await expect(heading(page)).toHaveText("Today’s songs are moving.");
  await page.evaluate(() => {
    const seen: string[] = [];
    Object.assign(window, { seen });
    for (const kind of ["animationstart", "transitionrun"]) {
      document.addEventListener(kind, () => seen.push(kind));
    }
  });
  await page.getByRole("option").nth(5).hover();
  await segue.goOn();
  await expect(heading(page)).toHaveText("All 30 songs are in YouTube Music.");
  return page.evaluate(() => [...new Set((window as unknown as { seen: string[] }).seen)].sort());
}

test("the shelf moves", async ({ page, segue }) => {
  // Without this the next test could not fail.
  expect(await motionOfTheShelf(page, segue)).toEqual(["animationstart", "transitionrun"]);
});

test("the shelf does not move with reduced motion", async ({ page, segue }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  expect(await motionOfTheShelf(page, segue)).toEqual([]);
});

test("the whole way by keyboard alone", async ({ page, segue }) => {
  const spotify = await segue.reset({ library: "modest", searches: 20 });
  const button = (name: string | RegExp) => page.getByRole("button", { name });
  const spotifyPart = page.getByRole("region", { name: "Spotify" });
  const googlePart = page.getByRole("region", { name: "Google" });

  await page.goto("/");
  await tabAndType(page, spotifyPart.getByLabel("Client ID"), SPOTIFY_ID);
  await tabAndPress(page, button("Connect Spotify"));
  await expect(heading(page)).toHaveText("Now connect Google");
  await tabAndType(page, googlePart.getByLabel("Client ID"), GOOGLE_ID);
  await tabAndType(page, googlePart.getByRole("textbox", { name: "Client secret" }), GOOGLE_SECRET);
  await tabAndPress(page, button("Connect Google"));
  await tabAndPress(page, button("Read my Spotify library"));

  await expect(heading(page)).toHaveText("Choose what to move");
  const likes = page.getByRole("checkbox", { name: /^Liked songs/ });
  await tabTo(page, likes);
  await page.keyboard.press("Space");
  await expect(likes).not.toBeChecked();
  await page.keyboard.press("Space");
  await expect(likes).toBeChecked();
  await tabAndPress(page, button("Test with 5 songs"));
  await tabAndPress(page, button("Like 5 songs on YouTube"));
  await tabAndPress(page, button("Yes, they’re there"));

  await expect(heading(page)).toHaveText("Read this before you start");
  await segue.failNext("videos.rate", 404, "videoNotFound");
  await tabAndPress(page, button("Like 25 songs on Jane Doe"));
  await expect(heading(page)).toHaveText("Today’s songs are done. The next 10 start at 11:05.");
  await tabTo(page, page.getByRole("option").first());
  await page.keyboard.press("End");
  const failed = page.getByRole("option", { name: "Hollow Engine" });
  for (let step = 0; step < 20; step += 1) {
    if (await failed.evaluate((element) => element === document.activeElement)) break;
    await page.keyboard.press("ArrowLeft");
  }
  await expect(failed).toBeFocused();
  await page.keyboard.press("Enter");

  await expect(heading(page)).toHaveText("1 song could not be moved");
  const link = page.getByRole("textbox", { name: "Paste a YouTube link" });
  await tabAndType(page, link, "https://youtu.be/right-video");
  await tabAndPress(page, button("Use this match"));
  await expect(heading(page)).toHaveText("Nothing needs you right now.");
  await tabAndPress(page, page.getByRole("link", { name: "Shelf" }));
  await tabAndPress(page, button("Pause"));
  await expect(heading(page)).toHaveText("The move is paused.");
  await tabAndPress(page, button("Resume"));
  await expect(heading(page)).toHaveText(/^Today’s songs are done\./);
  await segue.nextDay();

  await expect(heading(page)).toHaveText("All 30 songs are in YouTube Music.");
  const others = spotify.likes.filter((_, place) => place !== 5);
  const { likes: liked } = await segue.youtube();
  expect([...liked].sort()).toEqual(
    [...others, "The one that was meant by Harbour Records"].sort(),
  );
  await tabAndPress(page, button("Remove access and data"));
  await expect(button("Keep them")).toBeFocused();
  await tabAndPress(page, page.getByRole("dialog").getByRole("button", { name: /^Remove/ }));
  await expect(page.getByRole("heading", { name: "Access and data are removed" })).toBeFocused();
  await tabTo(page, page.getByRole("link", { name: "download it as JSON" }));
  await Promise.all([page.waitForEvent("download"), page.keyboard.press("Enter")]);
});
