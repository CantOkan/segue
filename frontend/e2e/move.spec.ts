import { type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { type Playlist, expect, test } from "./segue";
import { dayIsOver, heading, passTheTest, setUp } from "./steps";

/** Segue's file, as far as this test looks at it. */
interface Library {
  lists: { name: string; songs: { title: string; artists: string[] }[] }[];
  by_hand: { name: string }[];
}

interface Download {
  lists: Playlist[];
  byHand: string[];
}

test("the whole move: 250 likes and 2 playlists, from Set up to Finished", async ({
  page,
  segue,
}) => {
  test.setTimeout(120_000);
  const spotify = await segue.reset({ library: "whole" });
  expect(spotify.likes).toHaveLength(250);

  await setUp(page);
  const library = {
    lists: [{ title: "Liked Songs", songs: spotify.likes }, ...spotify.playlists],
    byHand: ["Harbour Stories", "Night Boats"],
  };
  expect(await download(page)).toEqual(library);

  await page.getByRole("button", { name: "Test with 5 songs" }).click();
  await expect(
    page.getByRole("button", { name: "Like 5 songs and create 2 playlists on YouTube" }),
  ).toBeVisible();
  expect(await segue.youtube()).toEqual({ likes: [], likes_sent: [], playlists: [] });

  await passTheTest(page);
  const tested = spotify.likes.slice(0, 5);
  const afterTest = await segue.youtube();
  expect(afterTest.likes, "the likes of the test").toEqual(tested);
  expect(byTitle(afterTest.playlists), "the playlists of the test").toEqual(
    byTitle(spotify.playlists).map(({ title, songs }) => ({
      title,
      songs: songs.filter((song) => tested.includes(song)),
    })),
  );
  const announced = await announcedDays(page);
  await page.getByRole("button", { name: /^Like 245 songs .* on Jane Doe$/ }).click();

  let days = 1;
  while ((await dayIsOver(page)) === "waiting") {
    const { likes_sent: sent } = await segue.youtube();
    expect(sent, "the oldest likes first").toEqual(spotify.likes.slice(0, sent.length));
    await segue.nextDay();
    days += 1;
    if (days === 2) await reloadInTheMiddle(page);
  }
  expect(Math.abs(days - announced), `${days} days, not ${announced}`).toBeLessThanOrEqual(1);

  await expect(heading(page)).toHaveText("All 270 songs are in YouTube Music.");
  await expect(page.getByRole("heading", { level: 2 }).first()).toHaveText(
    "You can cancel Spotify Premium now.",
  );
  const youtube = await segue.youtube();
  expect(youtube.likes, "every like, in the same order").toEqual(spotify.likes);
  expect(youtube.likes_sent, "every like once").toEqual(spotify.likes);
  expect(byTitle(youtube.playlists), "both playlists, complete, and no other").toEqual(
    byTitle(spotify.playlists),
  );

  // Before Spotify is cancelled. And what the last step promises to keep is still there after it.
  expect(await download(page)).toEqual(library);
  await page.getByRole("button", { name: "Remove access and data" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Remove access and data" }).click();
  await expect(page.getByRole("heading", { name: "Access and data are removed" })).toBeVisible();
  expect(await download(page)).toEqual(library);
});

/** YouTube has them in the order in which the move came to them. */
function byTitle(playlists: Playlist[]): Playlist[] {
  return playlists.toSorted((a, b) => a.title.localeCompare(b.title));
}

/** The JSON file, down to what is needed to find every song again. */
async function download(page: Page): Promise<Download> {
  const link = page.getByRole("link", { name: /^download .* as JSON$/i });
  const [file] = await Promise.all([page.waitForEvent("download"), link.click()]);
  expect(file.suggestedFilename()).toBe("segue-library.json");
  const { lists, by_hand } = JSON.parse(await readFile(await file.path(), "utf8")) as Library;
  return {
    lists: lists.map(({ name, songs }) => ({
      title: name,
      songs: songs.map((song) => `${song.title} by ${song.artists[0]}`),
    })),
    byHand: by_hand.map((one) => one.name).sort(),
  };
}

async function announcedDays(page: Page): Promise<number> {
  const lead = page.getByText(/^This will take about \d+ days/);
  return Number(/\d+/.exec(await lead.innerText())?.[0]);
}

/** Somebody comes back while songs move: the page knows how far it is, and goes on. */
async function reloadInTheMiddle(page: Page): Promise<void> {
  const moving = page.getByRole("heading", { level: 1, name: "Today’s songs are moving." });
  const moved = async () => {
    const text = await page.getByText(/^\d+ of 270 songs moved\./).innerText();
    return Number.parseInt(text);
  };
  await expect(moving).toBeVisible();
  const before = await moved();
  await expect.poll(moved).toBeGreaterThan(before);
  const last = await moved();
  await page.reload();
  await expect(moving).toBeVisible();
  const after = await moved();
  expect(after).toBeGreaterThanOrEqual(last);
  await expect.poll(moved).toBeGreaterThan(after);
}
