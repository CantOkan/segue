import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { ByHandItem, Move } from "../api/client";
import { aMove, aShelf, anItem, fakeApi, refuse } from "../test/fakeApi";
import { open } from "../test/open";

const SEARCH = "https://music.youtube.com/search?q=";

function server(
  items: ByHandItem[],
  { move = {}, more = {} }: { move?: Partial<Move>; more?: Record<string, unknown> } = {},
) {
  const ticks = items.map((item): [string, unknown] => [
    `POST /by-hand/${item.id}`,
    ({ done }: { done: boolean }) => ({ ...item, done }),
  ]);
  return fakeApi({
    "GET /migration": aMove({ state: "running", test_passed: true, ...move }),
    "GET /migration/shelf": aShelf(["moved"]),
    "GET /by-hand": items,
    ...Object.fromEntries(ticks),
    ...more,
  });
}

const title = () => screen.findByRole("heading", { level: 1 });
const group = async (name: string) => within(await screen.findByRole("region", { name }));
const box = (name: RegExp) => screen.getByRole("checkbox", { name });

test("by-hand items are grouped by kind, open YouTube Music and can be ticked off", async () => {
  const url = `${SEARCH}Winter%20Rooms`;
  const album = anItem("album", "Winter Rooms", { detail: "Paper Lanterns", url });
  const { asked } = server([
    anItem("artist", "Ada Merritt", { detail: "Followed artist" }),
    album,
    anItem("playlist", "Discover Weekly", { detail: "Made by Spotify" }),
    anItem("album", "Northern Coast"),
    anItem("episode", "Episode 12", { detail: "Podcast episode in Road trip" }),
    anItem("podcast", "Harbour Talk"),
    anItem("song", "Garage Tape", { detail: "Local file in Road trip" }),
  ]);
  const { user } = open("/by-hand");
  await title();
  expect(screen.getAllByRole("heading", { level: 2 }).map((one) => one.textContent)).toEqual([
    "Albums",
    "Podcasts",
    "Artists",
    "Playlists",
    "Songs",
    "Podcast episodes",
  ]);
  const albums = await group("Albums");
  expect(albums.getByText("YouTube doesn’t let apps save albums.")).toBeVisible();
  expect(albums.getAllByRole("checkbox")).toHaveLength(2);
  const link = albums.getByRole("link", { name: /^Search for Winter Rooms/ });
  expect(link).toHaveAttribute("href", url);
  expect(link).toHaveAttribute("target", "_blank");

  await user.click(box(/^Winter Rooms Paper Lanterns$/));
  await waitFor(() => {
    expect(asked).toContainEqual({ route: `POST /by-hand/${album.id}`, body: { done: true } });
  });
  expect(box(/^Winter Rooms/)).toBeChecked();
  expect(box(/^Winter Rooms/)).toHaveFocus();
});

test("the heading counts what is left, and a ticked item stays where it is", async () => {
  server([anItem("album", "One"), anItem("album", "Two"), anItem("podcast", "Three")]);
  const { user } = open("/by-hand");
  expect(await title()).toHaveTextContent("2 albums and 1 podcast to add yourself");
  const names = () => screen.getAllByRole("checkbox").map((one) => one.closest("li")?.textContent);
  const before = names();
  await user.click(box(/One/));
  expect(await title()).toHaveTextContent("1 album and 1 podcast to add yourself");
  await user.click(box(/Two/));
  await user.click(box(/Three/));
  expect(await title()).toHaveTextContent("You have ticked off everything.");
  expect(names()).toEqual(before);
  await user.click(box(/Two/));
  expect(await title()).toHaveTextContent("1 album to add yourself");
});

test("a tick that was not saved goes away again, and the page says why", async () => {
  const album = anItem("album", "One");
  const gone = "This isn't on the list any more. Reload the page.";
  server([album], { more: { [`POST /by-hand/${album.id}`]: refuse(404, gone) } });
  const { user } = open("/by-hand");
  await title();
  await user.click(box(/One/));
  expect(await screen.findByRole("alert")).toHaveTextContent(gone);
  expect(box(/One/)).not.toBeChecked();
});

test("what nobody can search for has no link", async () => {
  server([anItem("song", "A song that is no longer on Spotify")]);
  open("/by-hand");
  expect(await screen.findByRole("checkbox")).toBeVisible();
  expect(screen.queryByRole("link", { name: /^Search/ })).not.toBeInTheDocument();
});

describe("songs", () => {
  test("before the clean-up they are what Segue cannot move", async () => {
    server([anItem("song", "Garage Tape", { detail: "Local file in Road trip" })]);
    open("/by-hand");
    expect((await group("Songs")).getByText(/files from your computer/)).toBeVisible();
  });

  test("after it they are also those that were not moved, each with the reason", async () => {
    const detail = "Ada Merritt · You skipped this song.";
    server([anItem("song", "Teardrop", { detail })], {
      move: { state: "finished", cleaned_up: true },
    });
    open("/by-hand");
    const songs = await group("Songs");
    expect(songs.getByText("These songs were not moved. Each one says why.")).toBeVisible();
    expect(songs.getByText("Ada Merritt")).toBeVisible();
    expect(songs.getByText("You skipped this song.")).toBeVisible();
  });
});

test("what could not be read has its own group, and says what to do", async () => {
  const problem = { cause: "problem" } as const;
  server([
    anItem("playlist", "Discover Weekly", { detail: "Made by Spotify" }),
    anItem("playlist", "Gym", { detail: "This playlist could not be opened", ...problem }),
    anItem("playlist", "Liked Songs: some entries may be missing", problem),
    anItem("album", "Saved albums: some entries may be missing", problem),
  ]);
  open("/by-hand");
  expect(await title()).toHaveTextContent("1 playlist to add yourself, 3 lists to check");
  const unread = await group("Lists that Segue could not read in full");
  expect(unread.getAllByRole("checkbox")).toHaveLength(3);
  expect(unread.getByText(/^Compare them on Spotify with/)).toBeVisible();
  expect(unread.getByText("This playlist could not be opened")).toBeVisible();
  expect((await group("Playlists")).getAllByRole("checkbox")).toHaveLength(1);
  expect(screen.queryByRole("region", { name: "Albums" })).not.toBeInTheDocument();
});

test("an empty list says so", async () => {
  server([]);
  open("/by-hand");
  expect(await title()).toHaveTextContent("There is nothing to add yourself.");
  expect(screen.queryByRole("region")).not.toBeInTheDocument();
});

test("without the list the page says why", async () => {
  server([], { more: { "GET /by-hand": refuse(500, "Something went wrong inside Segue.") } });
  open("/by-hand");
  expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
});

test("Needs you leads to the list", async () => {
  server([anItem("album", "One"), anItem("podcast", "Two", { done: true })], {
    more: { "GET /review": [], "GET /failures": [] },
  });
  const { user } = open("/needs-you");
  await user.click(await screen.findByRole("link", { name: /^1\s+album to add yourself$/ }));
  expect(window.location.pathname).toBe("/by-hand");
  expect(await title()).toHaveFocus();
});
