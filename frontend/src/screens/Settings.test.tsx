import { act, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import type { Connection, Move } from "../api/client";
import { leaveFor } from "../leave";
import {
  FakeEventSource,
  aMove,
  aReport,
  aShelf,
  fakeApi,
  google,
  limits,
  noGoogle,
  noSpotify,
  refuse,
  spotify,
} from "../test/fakeApi";
import { open } from "../test/open";

vi.mock("../leave");

beforeEach(() => {
  vi.mocked(leaveFor).mockReset();
  vi.spyOn(navigator, "language", "get").mockReturnValue("tr-TR"); // 24 hours
});

const TODAY = { ...limits, searches_left: 39, writes_left: 76, next_reset: "2026-12-25T08:00:00Z" };
const REMOVE = "Remove access and data";

function server(
  move: Partial<Move> = { state: "paused" },
  { connections = [spotify, google], ...more }: Record<string, unknown> = {},
) {
  return fakeApi({
    "GET /migration": aMove({ test_passed: true, ...move }),
    "GET /migration/shelf": aShelf(["moved", "waiting", "skipped"]),
    "GET /connections": connections,
    "GET /limits": TODAY,
    ...more,
  });
}

const title = () => screen.findByRole("heading", { level: 1 });
const row = (name: string) => {
  const item = screen.getByText(name).closest("li");
  if (item === null) throw new Error(`There is no row for ${name}`);
  return within(item);
};

test("Settings shows today's usage and the second-project warning", async () => {
  server();
  open("/settings");
  const time = new Date(TODAY.next_reset).toLocaleTimeString("tr-TR", {
    hour: "2-digit",
    minute: "2-digit",
  });
  expect(
    await screen.findByText(
      `61 of 100 searches and 120 of 196 likes and additions used today. Both start again at ${time.replace(/^0/, "")}.`,
    ),
  ).toBeVisible();
  expect(
    screen.getByText(
      "Don’t create a second Google project to get more searches. YouTube’s rules forbid it.",
    ),
  ).toBeVisible();
  expect(screen.queryByRole("button", { name: /Pause/ })).not.toBeInTheDocument();
});

test.each([
  { type: "allowance" as const },
  { type: "song" as const, id: 2, status: "moved" as const },
  { type: "state" as const, state: "running" as const, reason: null },
])("the usage is asked for again after an event: $type", async (event) => {
  const { routes } = server({ state: "running" });
  open("/settings");
  await screen.findByText(/^61 of 100 searches/);
  routes["GET /limits"] = { ...TODAY, searches_left: 0 };
  act(() => {
    FakeEventSource.send(event);
  });
  expect(await screen.findByText(/^100 of 100 searches/)).toBeVisible();
});

test("the usage starts again with YouTube’s new day, even if nothing happens", async () => {
  const { routes } = server();
  vi.useFakeTimers({ now: new Date("2026-12-25T07:59:30Z"), shouldAdvanceTime: true });
  open("/settings");
  await screen.findByText(/^61 of 100 searches/);
  routes["GET /limits"] = { ...limits, next_reset: "2026-12-26T08:00:00Z" };
  act(() => {
    vi.advanceTimersByTime(60_000);
  });
  expect(await screen.findByText(/^0 of 100 searches and 0 of 196/)).toBeVisible();
});

describe("the accounts", () => {
  const expired = (one: Connection): Connection => ({ ...one, status: "expired" });

  test.each([
    [[spotify, google], "Segue is signed in to Spotify and Google"],
    [[spotify, expired(google)], "Access to Google has ended"],
    [[expired(spotify), expired(google)], "Access to Spotify and Google has ended"],
    [[spotify, noGoogle], "Segue is only signed in to Spotify"],
    [[noSpotify, noGoogle], "Segue isn’t signed in yet"],
  ])("the heading says how it is: %#", async (connections, text) => {
    server({ state: "choosing", test_passed: false }, { connections });
    open("/settings");
    expect(await title()).toHaveTextContent(text);
    expect(document.title).toBe(`${text} – Segue`);
  });

  test("each has its name, and a way to sign in again", async () => {
    const { asked } = server(
      { state: "running" },
      { "POST /connect/youtube": { open: "https://google.example/a" } },
    );
    const { user } = open("/settings");
    await title();
    expect(row("Spotify").getByText("Jane Doe")).toBeVisible();
    expect(row("Google").getByText("Jane’s music")).toBeVisible();
    await user.click(row("Google").getByRole("button", { name: "Sign in again to Google" }));
    await waitFor(() => {
      expect(leaveFor).toHaveBeenCalledWith("https://google.example/a");
    });
    expect(asked).toContainEqual({ route: "POST /connect/youtube", body: {} });
  });

  test("one that is not connected leads to Set up", async () => {
    server({ state: "choosing", test_passed: false }, { connections: [spotify, noGoogle] });
    open("/settings");
    await title();
    expect(row("Google").getByRole("link", { name: "Connect Google" })).toHaveAttribute(
      "href",
      "/setup",
    );
  });

  test("a refusal is shown with its account", async () => {
    const { user } =
      (server({}, { "POST /connect/spotify": refuse(422, "Enter the client ID.") }),
      open("/settings"));
    await title();
    await user.click(row("Spotify").getByRole("button", { name: /^Sign in again/ }));
    expect(await row("Spotify").findByRole("alert")).toHaveTextContent("Enter the client ID.");
  });
});

describe("ending the move halfway", () => {
  test.each([
    ["running", "Pause the move first."],
    ["checking", "Pause the move first."],
    ["testing", "Wait until the test is over."],
  ] as const)("is not possible while %s", async (state, first) => {
    const { asked } = server({ state });
    const { user } = open("/settings");
    await title();
    expect(screen.getByText(first)).toBeVisible();
    const remove = screen.getByRole("button", { name: REMOVE });
    expect(remove).toHaveAttribute("aria-disabled", "true");
    await user.click(remove);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(asked.map((one) => one.route)).not.toContain("POST /finish");
  });

  const DATA_FOLDER = "To start another move later, Segue needs a new data folder.";
  const ask = async () => {
    const { user } = open("/settings");
    await title();
    await user.click(screen.getByRole("button", { name: REMOVE }));
    return within(await screen.findByRole("dialog"));
  };

  test.each([
    ["before the test", { state: "choosing", test_passed: false }],
    ["after a test that stopped", { state: "paused", test_passed: false }],
    ["after the test", { state: "paused", test_passed: true }],
  ] as const)("says what becomes of the rest and of a next move: %s", async (_, move) => {
    server(move);
    const dialog = await ask();
    expect(dialog.getByText(DATA_FOLDER)).toBeVisible();
    expect(await dialog.findByText(/The 2 songs that are left go onto your list/)).toBeVisible();
  });

  test("before Spotify was read there are no songs that are left", async () => {
    const { asked } = server(
      { state: "choosing", test_passed: false },
      { "GET /migration/shelf": aShelf([]) },
    );
    const dialog = await ask();
    await waitFor(() => {
      expect(asked.map((one) => one.route)).toContain("GET /migration/shelf");
    });
    expect(dialog.getByText(DATA_FOLDER)).toBeVisible();
    expect(dialog.queryByText(/left go/)).not.toBeInTheDocument();
  });

  test("asks first, and then the page has nothing left to set", async () => {
    const { routes } = server();
    routes["POST /finish"] = () => {
      routes["GET /migration"] = aMove({
        state: "finished",
        test_passed: true,
        cleaned_up: true,
        report: aReport({ songs_moved: 1, spotify_checked: false, access_revoked: true }),
        finished_at: "2026-12-24T12:00:00Z",
      });
      routes["GET /connections"] = [noSpotify, noGoogle];
      return { google_access_revoked: true, restart_needed: false };
    };
    const { user } = open("/settings");
    await title();
    await user.click(screen.getByRole("button", { name: REMOVE }));
    const ask = within(await screen.findByRole("dialog"));
    expect(ask.getByText(/The 2 songs that are left go onto your list/)).toBeVisible();
    await user.click(ask.getByRole("button", { name: REMOVE }));
    const done = await screen.findByRole("heading", { name: "Access and data are removed" });
    await waitFor(() => {
      expect(done).toHaveFocus();
    });
    expect(await title()).toHaveTextContent("Segue is signed out of Spotify and Google");
    expect(screen.queryByText(/searches/)).not.toBeInTheDocument();
    expect(screen.queryByText("Jane Doe")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /^Connect/ })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Result" })).toHaveAttribute("href", "/");
    expect(window.location.pathname).toBe("/settings");
  });
});

test("before the first sign-in there is nothing to remove", async () => {
  server({ state: "choosing", test_passed: false }, { connections: [noSpotify, noGoogle] });
  open("/settings");
  await title();
  expect(screen.queryByRole("button", { name: REMOVE })).not.toBeInTheDocument();
});

test("without an answer the page says why", async () => {
  server({}, { "GET /limits": refuse(500, "Something went wrong inside Segue.") });
  open("/settings");
  expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
});
