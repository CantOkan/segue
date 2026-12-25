import { act, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import type { Move } from "../../api/client";
import {
  FakeEventSource,
  aMove,
  aShelf,
  fakeApi,
  google,
  limits,
  spotify,
} from "../../test/fakeApi";
import { open } from "../../test/open";

const at = (seconds: number) => new Date(2026, 11, 24, 16, 41, seconds).toISOString();
const song = (title: string, seconds: number) => ({
  title,
  artist: "Talking Heads",
  at: at(seconds),
});

function server(move: Partial<Move> = {}) {
  return fakeApi({
    "GET /migration": aMove({ state: "running", test_passed: true, ...move }),
    "GET /migration/shelf": aShelf(["waiting", "waiting"]),
    "GET /connections": [spotify, google],
    "GET /limits": limits,
  });
}

const crossing = () => screen.findByRole("group", { name: "From Spotify to YouTube Music" });

beforeEach(() => {
  vi.spyOn(navigator, "language", "get").mockReturnValue("en-GB");
  vi.useFakeTimers({ now: new Date(2026, 11, 24, 16, 42), toFake: ["Date"] });
});

test("the top of the shelf shows where songs come from, where they go, and which one is moving", async () => {
  server({ latest: { moving: song("Once in a Lifetime", 55), moved: null } });
  open("/");
  const group = within(await crossing());
  expect(group.getByRole("img", { name: "Spotify" })).toBeVisible();
  const link = group.getByRole("link", { name: /^YouTube Music ?\(opens in a new tab\)$/ });
  expect(link).toHaveAttribute("href", "https://music.youtube.com/");
  expect(await crossing()).toHaveTextContent(
    "16:41:55 Moving “Once in a Lifetime” — Talking Heads",
  );
  // Once on the page is enough.
  expect(screen.getAllByRole("img", { name: "Spotify" })).toHaveLength(1);
});

test("the record goes on rolling from song to song, and lies still after the last one", async () => {
  server({ latest: { moving: song("One", 1), moved: null } });
  open("/");
  const group = await crossing();
  const rolling = group.querySelector(".rolling");
  expect(rolling).toBeVisible();
  act(() => {
    FakeEventSource.send({
      type: "latest",
      latest: { moving: song("Two", 3), moved: song("One", 3) },
    });
  });
  await waitFor(() => {
    expect(group).toHaveTextContent("16:41:03 Moving “Two”");
  });
  expect(group.querySelector(".rolling")).toBe(rolling); // a new one would begin anew
  act(() => {
    FakeEventSource.send({ type: "latest", latest: { moving: null, moved: song("Two", 5) } });
  });
  await waitFor(() => {
    expect(group).toHaveTextContent("16:41:05 Moved “Two”");
  });
  expect(group.querySelector(".rolling")).toBeNull();
});

test("when today’s songs are done, nothing is on its way and the last song stays", async () => {
  server({
    waiting_for: "tomorrow",
    latest: { moving: null, moved: song("Once in a Lifetime", 58) },
  });
  open("/");
  const group = await crossing();
  expect(group).toHaveTextContent("16:41:58 Moved “Once in a Lifetime” — Talking Heads");
  expect(group.querySelector(".rolling")).toBeNull();
});

test("before the first song the two services stand there alone", async () => {
  server();
  open("/");
  expect(await crossing()).toHaveTextContent(/^YouTube Music \(opens in a new tab\)$/);
});
