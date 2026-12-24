import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { Move, MoveState } from "./api/client";
import { queries } from "./api/queries";
import {
  FakeEventSource,
  aLibrary,
  aMove,
  aPlan,
  aReadLibrary,
  aShelf,
  aSongTest,
  fakeApi,
  google,
  limits,
  noGoogle,
  noSpotify,
  refuse,
  spotify,
} from "./test/fakeApi";
import { open } from "./test/open";

const shelf = aShelf(["moved", "review", "failed"], ["waiting", "review", "skipped"]);

function server(state: MoveState, more: Record<string, unknown> = {}) {
  return fakeApi({
    "GET /migration": aMove({ state, test_passed: !["choosing", "testing"].includes(state) }),
    "GET /connections": [spotify, google],
    "GET /library": aReadLibrary(),
    "GET /migration/shelf": shelf,
    "GET /migration/test": aSongTest(5),
    "GET /limits": limits,
    "GET /by-hand": [],
    "GET /review": [],
    "GET /failures": [],
    "POST /plan": aPlan(),
    ...more,
  });
}

const path = () => window.location.pathname;

test.each<[MoveState, string]>([
  ["choosing", "/choose"],
  ["testing", "/test"],
  ["test_check", "/test"],
  ["ready", "/start"],
  ["running", "/"],
  ["checking", "/"],
  ["paused", "/"],
  ["finished", "/finished"],
])("while %s, the start address leads to %s", async (state, expected) => {
  server(state);
  open("/");
  await screen.findByRole("heading", { level: 1 });
  await waitFor(() => {
    expect(path()).toBe(expected);
  });
});

test.each([
  ["nothing is connected", { "GET /connections": [noSpotify, noGoogle] }],
  ["only Spotify is connected", { "GET /connections": [spotify, noGoogle] }],
  [
    "Google has to sign in again",
    { "GET /connections": [spotify, { ...google, status: "expired" }] },
  ],
  ["the library is unread", { "GET /library": aLibrary() }],
])("while %s, it leads to Set up", async (_, more) => {
  const { asked } = server("choosing", more);
  open("/");
  await waitFor(() => {
    expect(path()).toBe("/setup");
  });
  if ("GET /connections" in more) {
    expect(asked.map((one) => one.route)).not.toContain("GET /library"); // slow, and not needed
  }
});

test("a slow answer from YouTube is explained", async () => {
  server("choosing", { "GET /library": () => new Promise(() => undefined) });
  open("/");
  expect(await screen.findByText("Reading your YouTube playlists.")).toBeVisible();
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Choose what to move");
});

test("without an answer the page says why", async () => {
  server("running", { "GET /migration": refuse(500, "Something went wrong inside Segue.") });
  open("/");
  expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong inside Segue.");
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
});

test("an error about something that is no longer needed does not stay", async () => {
  const { routes } = server("choosing", {
    "GET /connections": refuse(500, "Something went wrong inside Segue."),
  });
  open("/");
  await screen.findByRole("alert");
  routes["GET /migration"] = aMove({ state: "running", test_passed: true });
  act(() => {
    FakeEventSource.send({ type: "state", state: "running", reason: null });
  });
  await waitFor(() => {
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
      "Today’s songs are moving.",
    );
  });
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

test("an open screen that no longer fits gives way when the state changes", async () => {
  const { routes } = server("ready");
  open("/start");
  await screen.findByRole("heading", { level: 1 });
  await waitFor(() => {
    expect(fetch).toHaveBeenCalled();
  });
  routes["GET /migration"] = aMove({ state: "running", test_passed: true });
  act(() => {
    FakeEventSource.send({ type: "state", state: "running", reason: null });
  });
  await waitFor(() => {
    expect(path()).toBe("/");
  });
});

test.each([
  ["/choose", "ready"],
  ["/settings", "running"],
  ["/privacy", "running"],
  ["/needs-you", "running"],
  ["/by-hand", "finished"],
  ["/setup", "running"], // to sign in again
  ["/setup", "checking"],
  ["/setup", "paused"],
] satisfies [string, MoveState][])("%s stays open while %s", async (address, state) => {
  const { asked } = server(state);
  open(address);
  await screen.findByRole("heading", { level: 1 });
  await waitFor(() => {
    expect(asked.map((one) => one.route)).toContain("GET /migration");
  });
  expect(path()).toBe(address);
});

test("a paused test is not the shelf yet", async () => {
  server("paused", { "GET /migration": aMove({ state: "paused", test_passed: false }) });
  open("/");
  expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("The test is paused");
  expect(path()).toBe("/test");
});

test.each([
  ["/settings", "running", "finished"],
  ["/needs-you", "running", "checking"],
  ["/setup", "running", "paused"],
  ["/setup", "paused", "running"],
  ["/setup", "running", "checking"],
  ["/test", "test_check", "choosing"], // after a "No" the page says what to check
] satisfies [string, MoveState, MoveState][])(
  "%s stays open when %s becomes %s",
  async (address, before, after) => {
    const { routes, asked } = server(before);
    open(address);
    await waitFor(() => {
      expect(asked.map((one) => one.route)).toContain("GET /migration");
    });
    await screen.findByRole("heading", { level: 1 });
    asked.length = 0;
    routes["GET /migration"] = aMove({ state: after });
    act(() => {
      FakeEventSource.send({ type: "state", state: after, reason: null });
    });
    await waitFor(() => {
      expect(asked.map((one) => one.route)).toContain("GET /migration");
    });
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(path()).toBe(address);
  },
);

/** Each state of a move, and the screens that are open to it. The first one is where it leads. */
const STATES: Record<string, [Partial<Move>, ...string[]]> = {
  choosing: [{ state: "choosing" }, "/choose", "/setup", "/test"],
  testing: [{ state: "testing" }, "/test"],
  "test check": [{ state: "test_check" }, "/test"],
  "paused test": [{ state: "paused" }, "/test", "/setup"],
  ready: [{ state: "ready", test_passed: true }, "/start", "/choose"],
  running: [{ state: "running", test_passed: true }, "/", "/setup"],
  checking: [{ state: "checking", test_passed: true }, "/", "/setup"],
  paused: [{ state: "paused", test_passed: true }, "/", "/setup"],
  finished: [{ state: "finished", test_passed: true }, "/finished"],
};
const ALWAYS_OPEN = ["/settings", "/needs-you"];

describe("a state that changes while a screen is open never leaves the page blank", () => {
  test.each(
    Object.entries(STATES).flatMap(([before, [, ...screens]]) =>
      [...screens, ...ALWAYS_OPEN].map((address) => [address, before] as const),
    ),
  )("%s, while %s", async (address, before) => {
    for (const [after, [move, ...screens]] of Object.entries(STATES)) {
      if (after === before) continue;
      const { routes } = server("choosing", { "GET /migration": aMove(STATES[before]?.[0]) });
      const { queries: client } = open(address);
      await screen.findByRole("heading", { level: 1 });
      await waitFor(() => {
        expect(client.getQueryData(queries.move.queryKey)).toBeDefined();
      });
      expect(path(), before).toBe(address);
      routes["GET /migration"] = aMove(move);
      act(() => {
        FakeEventSource.send({ type: "state", state: aMove(move).state, reason: null });
      });
      const stays = screens.includes(address) || ALWAYS_OPEN.includes(address);
      await waitFor(() => {
        expect(path(), after).toBe(stays ? address : screens[0]);
        expect(screen.getAllByRole("heading", { level: 1 }), after).toHaveLength(1);
      });
      cleanup();
      FakeEventSource.opened = [];
    }
  });
});

test("an unknown address leads to the start", async () => {
  server("running");
  open("/nothing/here");
  await waitFor(() => {
    expect(path()).toBe("/");
  });
});

test("the header counts what needs the user once the move has started", async () => {
  server("running");
  open("/");
  const nav = within(await screen.findByRole("navigation"));
  expect(await nav.findByRole("link", { name: "Needs you (3)" })).toHaveAttribute(
    "href",
    "/needs-you",
  );
  expect(nav.getByRole("link", { name: "Settings" })).toBeVisible();
});

test("before the move there is nothing to count, and no shelf to ask for", async () => {
  const { asked } = server("ready");
  open("/settings");
  await screen.findByRole("heading", { level: 1 });
  await waitFor(() => {
    expect(asked.map((one) => one.route)).toContain("GET /migration");
  });
  expect(screen.queryByRole("link", { name: /Needs you/ })).not.toBeInTheDocument();
  expect(asked.map((one) => one.route)).not.toContain("GET /migration/shelf");
});

test("Needs you leads back to the shelf, and has no number when nothing waits", async () => {
  server("running", { "GET /migration/shelf": aShelf(["moved"]) });
  const { user } = open("/needs-you");
  await user.click(await screen.findByRole("link", { name: "Shelf" }));
  expect(path()).toBe("/");
  expect(await screen.findByRole("link", { name: "Needs you" })).toBeVisible();
});

test("a new page gets the title, and the focus on its heading", async () => {
  server("running");
  const { user } = open("/settings");
  expect(await screen.findByRole("heading", { level: 1 })).not.toHaveFocus();
  expect(document.title).toBe("Segue is signed in to Spotify and Google – Segue");
  await user.click(screen.getByRole("link", { name: "Privacy" }));
  const heading = screen.getByRole("heading", { level: 1 });
  expect(heading).toHaveFocus();
  expect(document.title).toBe(`${heading.textContent} – Segue`);
});

test("the first stop of the Tab key skips to the content", async () => {
  server("running");
  const { user } = open("/settings");
  await screen.findByRole("heading", { level: 1 });
  await user.tab();
  expect(screen.getByRole("link", { name: "Skip to the content" })).toHaveFocus();
  await user.keyboard("{Enter}");
  expect(screen.getByRole("heading", { level: 1 })).toHaveFocus();
});

test("every page has the privacy page, YouTube’s terms and the disclaimer", async () => {
  server("running");
  open("/settings");
  const footer = within(await screen.findByRole("contentinfo"));
  expect(footer.getByRole("link", { name: "Privacy" })).toHaveAttribute("href", "/privacy");
  expect(footer.getByRole("link", { name: /^YouTube Terms of Service/ })).toHaveAttribute(
    "href",
    "https://www.youtube.com/t/terms",
  );
  expect(footer.getByText("Not affiliated with Spotify or YouTube.")).toBeVisible();
});
