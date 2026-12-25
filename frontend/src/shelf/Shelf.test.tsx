import { act, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { Board, Move, Shelf, ShelfSong } from "../api/client";
import {
  FakeEventSource,
  aMove,
  aShelf,
  fakeApi,
  google,
  limits,
  refuse,
  spotify,
} from "../test/fakeApi";
import { open } from "../test/open";
import { setWindow } from "../test/window";

type Status = ShelfSong["status"];

const some = (count: number, status: Status) => Array.from({ length: count }, () => status);

/** Day 2 of a move: yesterday, today and three days to come. IDs count from 1. */
function aShelfOnDayTwo(): Shelf {
  const shelf = aShelf(
    [...some(95, "moved"), ...some(3, "review"), ...some(2, "failed")],
    ["moved", "review", "failed", "waiting"],
    some(84, "waiting"),
    some(84, "waiting"),
    some(20, "waiting"),
  );
  const kinds: Board["kind"][] = ["past", "today"];
  return {
    ...shelf,
    next: { starts_at: "2026-12-24T08:05:00Z", songs: 84 },
    finishes_at: "2026-12-26T08:05:00Z",
    boards: shelf.boards.map((one, day) => ({
      ...one,
      kind: kinds[day] ?? "planned",
      starts_at: `2026-12-${22 + day}T08:05:00Z`,
      songs: one.songs.map((song) =>
        song.id === 101 ? { ...song, title: "Creep", artist: "Radiohead" } : song,
      ),
    })),
  };
}

function withSong(id: number, changes: Partial<ShelfSong>): Shelf {
  const shelf = aShelfOnDayTwo();
  const boards = shelf.boards.map((one) => ({
    ...one,
    songs: one.songs.map((song) => (song.id === id ? { ...song, ...changes } : song)),
  }));
  return { ...shelf, boards };
}

/** The line above the shelf names this one, and none of those that are on it. */
const latest = {
  moving: null,
  moved: { title: "Hollow Engine", artist: "Mira Vale", at: "2026-12-23T18:00:00Z" },
};

function server(more: Record<string, unknown> = {}, move: Partial<Move> = {}) {
  return fakeApi({
    "GET /migration": aMove({ state: "running", test_passed: true, latest, ...move }),
    "GET /migration/shelf": aShelfOnDayTwo(),
    "GET /connections": [spotify, google],
    "GET /limits": limits,
    ...more,
  });
}

const boards = () => screen.findAllByRole("listbox");
const board = (name: RegExp) => screen.findByRole("listbox", { name });
const spine = (name: string) => screen.findByRole("option", { name });
const heading = () => screen.findByRole("heading", { level: 1 });

beforeEach(() => {
  localStorage.clear();
  vi.stubEnv("TZ", "Europe/Istanbul");
  vi.spyOn(navigator, "language", "get").mockReturnValue("en-GB");
  // Only the clock, on the evening of day 2
  vi.useFakeTimers({
    now: new Date("2026-12-23T18:00Z"),
    toFake: ["Date"],
    shouldAdvanceTime: true,
  });
});
afterEach(() => {
  vi.useRealTimers();
});

describe("the boards", () => {
  test("one board per day with its local date, and today marked Today", async () => {
    server();
    open("/");
    await boards();
    const days = screen.getAllByRole("heading", { level: 2 }).map((one) => one.textContent);
    expect(days).toEqual(["Tue 22 Dec", "Today", "Thu 24 Dec", "Fri 25 Dec", "Sat 26 Dec"]);
  });

  test("the names of the days change at midnight, also while the page is open", async () => {
    vi.useFakeTimers({ now: new Date("2026-12-23T18:00Z"), shouldAdvanceTime: true });
    server({}, { waiting_for: "tomorrow" });
    open("/");
    await boards();
    const said = () => screen.getAllByRole("heading").map((one) => one.textContent);
    expect(said().slice(0, 4)).toEqual([
      "Today’s songs are done. The next 84 start at 11:05.",
      "Tue 22 Dec",
      "Today",
      "Thu 24 Dec",
    ]);
    act(() => {
      vi.setSystemTime(new Date("2026-12-23T21:00Z"));
      vi.advanceTimersByTime(60_000);
    });
    expect(said().slice(0, 4)).toEqual([
      "The next 84 songs start at 11:05.",
      "Tue 22 Dec",
      "Wed 23 Dec",
      "Today, from 11:05",
    ]);
    expect(await board(/^Today, from 11:05, 84 waiting$/)).toBeInTheDocument();
  });

  test("board summary counts each status in words", async () => {
    server();
    open("/");
    const past = await board(/^Tue 22 Dec/);
    expect(past).toHaveAccessibleName("Tue 22 Dec, 95 moved, 3 to review, 2 failed");
    for (const text of ["95 moved", "3 to review", "2 failed"]) {
      expect(screen.getByText(text)).toBeVisible();
    }
  });

  test("spine label gives title, artist and status", async () => {
    server();
    open("/");
    expect(await spine("Creep, Radiohead, moved")).toBeInTheDocument();
  });

  test("after 14 planned days one line stands for the rest", async () => {
    const days = Array.from({ length: 36 }, () => some(1, "waiting"));
    const long = aShelf(...days);
    const start = Date.parse("2026-12-24T08:05Z");
    const shelf = {
      ...long,
      boards: long.boards.map((one, day) => ({
        ...one,
        starts_at: new Date(start + day * 86_400_000).toISOString(),
      })),
    };
    server({ "GET /migration/shelf": shelf });
    open("/");
    expect(await boards()).toHaveLength(15);
    expect(screen.getByText("and 21 more days, until Thu 28 Jan")).toBeVisible();
  });
});

describe("late in a long move", () => {
  /** 35 past days, today, and one to come. Each has two songs. */
  function late(): Shelf {
    const shelf = aShelf(...Array.from({ length: 37 }, () => some(2, "moved")));
    const today = Date.parse("2026-12-23T08:05Z");
    return {
      ...shelf,
      boards: shelf.boards.map((one, day) => ({
        ...one,
        kind: day < 35 ? "past" : day === 35 ? "today" : "planned",
        starts_at: new Date(today + (day - 35) * 86_400_000).toISOString(),
      })),
    };
  }
  const days = () => screen.getAllByRole("heading", { level: 2 }).map((one) => one.textContent);

  test.each(["wide", "phone"] as const)(
    "the oldest days are behind a button that keeps the focus: %s",
    async (window) => {
      setWindow(window);
      server({ "GET /migration/shelf": late() });
      const { user } = open("/");
      const button = await screen.findByRole("button", { name: "Show 23 earlier days" });
      expect(days()).toHaveLength(10 + 2 + 2);
      expect(days()[0]).toMatch(/^Fri 11 Dec/);
      await user.click(button);
      expect(days()).toHaveLength(37);
      expect(days()[0]).toMatch(/^Wed 18 Nov/);
      expect(button).toHaveFocus();
      expect(button).toHaveTextContent("Hide 23 earlier days");
      await user.click(button);
      expect(days()).toHaveLength(14);
      expect(button).toHaveFocus();
    },
  );

  test("the keys only lead to boards that are shown", async () => {
    server({ "GET /migration/shelf": late() });
    const { user } = open("/");
    const [oldest, next] = await boards();
    if (!oldest || !next) throw new Error("There are 14 boards");
    act(() => {
      within(next).getAllByRole("option")[0]?.focus();
    });
    await user.keyboard("{ArrowUp}{ArrowUp}");
    expect(within(oldest).getAllByRole("option")[0]).toHaveFocus();
  });

  test("a low board shows the title beside it, and not on the spine", async () => {
    server({ "GET /migration/shelf": late() });
    const { user } = open("/");
    const [low] = await boards();
    const [one] = within(low ?? document.body).getAllByRole("option");
    if (!one) throw new Error("There are 2 songs");
    await user.hover(one);
    expect(one).toBeEmptyDOMElement();
    expect(one).toHaveClass("open");
    expect(screen.getByText(/^Tune \d+$/)).toBeVisible();
  });
});

describe("with the keyboard", () => {
  test("each board is one tab stop and arrow keys move between spines", async () => {
    server();
    const { user } = open("/");
    const all = await boards();
    const stops = all.map((one) => one.querySelectorAll('[tabindex="0"]').length);
    expect(stops).toEqual([1, 1, 1, 1, 1]);
    const today = within(await board(/^Today/)).getAllByRole("option");

    act(() => {
      today[0]?.focus();
    });
    await user.keyboard("{ArrowRight}{ArrowRight}");
    expect(today[2]).toHaveFocus();
    await user.keyboard("{ArrowLeft}");
    expect(today[1]).toHaveFocus();
    await user.keyboard("{End}{ArrowRight}");
    expect(today[3]).toHaveFocus();
    await user.keyboard("{Home}{ArrowLeft}");
    expect(today[0]).toHaveFocus();

    await user.keyboard("{ArrowRight}{Tab}"); // to the next board
    expect(within(await board(/^Thu 24 Dec/)).getAllByRole("option")[0]).toHaveFocus();
    await user.keyboard("{Shift>}{Tab}{/Shift}"); // and back to the same spine
    expect(today[1]).toHaveFocus();
  });

  test("up and down go to the nearest spine of the next board", async () => {
    server();
    const { user } = open("/");
    const past = within(await board(/^Tue 22 Dec/)).getAllByRole("option");
    const today = within(await board(/^Today/)).getAllByRole("option");
    act(() => {
      today[2]?.focus();
    });
    await user.keyboard("{ArrowUp}");
    expect(past[2]).toHaveFocus();
    await user.keyboard("{ArrowUp}"); // there is none above
    expect(past[2]).toHaveFocus();
    await user.keyboard("{End}{ArrowDown}");
    expect(today[3]).toHaveFocus(); // the last one, because this board is shorter
  });

  test("keys of the browser are left alone", async () => {
    server();
    const { user } = open("/");
    const today = within(await board(/^Today/)).getAllByRole("option");
    act(() => {
      today[0]?.focus();
    });
    await user.keyboard("{Alt>}{ArrowRight}{/Alt}");
    expect(today[0]).toHaveFocus();
  });

  test.each([
    ["to review", 102],
    ["failed", 103],
  ])("Enter on a song that is %s opens Needs you at that song", async (state, id) => {
    server();
    const { user } = open("/");
    const one = within(await board(/^Today/)).getByRole("option", { name: new RegExp(state) });
    act(() => {
      one.focus();
    });
    await user.keyboard("{Enter}");
    expect(window.location.pathname + window.location.hash).toBe(`/needs-you#song-${id}`);
  });

  test("Enter on a song that needs nothing does nothing", async () => {
    server();
    const { user } = open("/");
    const creep = await spine("Creep, Radiohead, moved");
    act(() => {
      creep.focus();
    });
    await user.keyboard("{Enter}");
    expect(window.location.pathname).toBe("/");
  });
});

test("a spine is not called selected, because nothing can be selected here", async () => {
  server();
  open("/");
  for (const one of await boards()) expect(one).toHaveAttribute("aria-multiselectable", "true");
  expect(document.querySelector("[aria-selected]")).toBeNull();
});

describe("the open spine", () => {
  test("shows its title, and title, artist and state stand in place of the counts", async () => {
    server();
    const { user } = open("/");
    const creep = await spine("Creep, Radiohead, moved");
    expect(screen.queryByText("Radiohead")).not.toBeInTheDocument();
    await user.hover(creep);
    expect(within(creep).getByText("Creep")).toBeInTheDocument();
    expect(screen.getByText("Radiohead")).toBeVisible();
    expect(screen.getByText("Moved")).toBeVisible();
    await user.unhover(creep);
    expect(screen.queryByText("Radiohead")).not.toBeInTheDocument();
  });

  test("is never narrower than it was, and the others know how much room it takes", async () => {
    server({ "GET /migration/shelf": withSong(102, { duration_s: 720 }) });
    const { user } = open("/");
    const today = await board(/^Today/);
    const [usual, long] = within(today).getAllByRole("option");
    if (!usual || !long) throw new Error("There are 4 songs");
    const room = () => today.style.getPropertyValue("--open");
    expect(room()).toBe("");
    await user.hover(usual);
    expect(room()).toBe(`max(26px, ${usual.style.getPropertyValue("--width")})`);
    await user.hover(long);
    expect(room()).toBe(`max(26px, ${long.style.getPropertyValue("--width")})`);
    expect(Number.parseFloat(room().slice(10))).toBeCloseTo((600 / 21_000) * 100);
  });

  test("the one with the focus opens too, and the pointer comes first", async () => {
    server();
    const { user } = open("/");
    const today = within(await board(/^Today/)).getAllByRole("option");
    act(() => {
      today[0]?.focus();
    });
    expect(screen.getByText("Radiohead")).toBeVisible();
    const review = within(await board(/^Today/)).getByRole("option", { name: /to review/ });
    await user.hover(review);
    expect(screen.queryByText("Radiohead")).not.toBeInTheDocument();
    expect(screen.getByText("To review")).toBeVisible();
    await user.unhover(review);
    expect(screen.getByText("Radiohead")).toBeVisible();
  });
});

const send = (event: Parameters<typeof FakeEventSource.send>[0]) => {
  act(() => {
    FakeEventSource.send(event);
  });
};

describe("while songs move", () => {
  test("a song event changes only that spine", async () => {
    server();
    open("/");
    await boards();
    const before = screen.getAllByRole("option").map((one) => one.outerHTML);
    send({ type: "song", id: 104, status: "moved" });
    await waitFor(() => {
      expect(screen.getByText(/^97 of 292 songs moved\./)).toBeInTheDocument();
    });
    const after = screen.getAllByRole("option").map((one) => one.outerHTML);
    const changed = after.flatMap((html, index) => (html === before[index] ? [] : [index + 1]));
    expect(changed).toEqual([104]);
    expect(await board(/^Today, 2 moved, 1 to review, 1 failed$/)).toBeInTheDocument();
  });

  test("a song slides into place when it has just moved, and not after a reload", async () => {
    const { routes } = server();
    open("/");
    await boards();
    const arrived = () => document.querySelectorAll(".arrived").length;
    expect(arrived()).toBe(0);
    routes["GET /migration/shelf"] = withSong(104, { status: "moved" });
    send({ type: "song", id: 104, status: "moved" });
    await waitFor(() => {
      expect(arrived()).toBe(1);
    });
    send({ type: "state", state: "running", reason: null }); // the shelf is read again
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(arrived()).toBe(1);
  });
});

describe("when a spine moves to another board", () => {
  const names = (board: HTMLElement) =>
    within(board)
      .getAllByRole("option")
      .map((one) => one.getAttribute("aria-label"));

  /** The first song of tomorrow moves today, because the day had more room than expected. */
  async function moveOneOfTomorrow() {
    const { routes } = server();
    open("/");
    const planned = within(await board(/^Thu 24 Dec/)).getAllByRole("option");
    act(() => {
      planned[0]?.focus();
    });
    routes["GET /migration/shelf"] = () => new Promise(() => undefined);
    send({ type: "song", id: 105, status: "moved" });
    await waitFor(async () => {
      expect(names(await board(/^Today/))).toContain("Tune 105, Paper Lanterns, moved");
    });
    return { routes };
  }

  test("it slides into place there", async () => {
    await moveOneOfTomorrow();
    const arrived = [...document.querySelectorAll(".arrived")];
    expect(arrived.map((one) => one.getAttribute("aria-label"))).toEqual([
      "Tune 105, Paper Lanterns, moved",
    ]);
  });

  test("the focus follows it", async () => {
    await moveOneOfTomorrow();
    const today = within(await board(/^Today/)).getAllByRole("option");
    expect(today[3]).toHaveFocus();
    expect(today[3]).toHaveAccessibleName("Tune 105, Paper Lanterns, moved");
  });

  /** Reads the shelf again, without these songs. */
  async function without(focused: string, isGone: (song: ShelfSong) => boolean) {
    const { routes } = server();
    open("/");
    const one = await spine(focused);
    act(() => {
      one.focus();
    });
    const shelf = aShelfOnDayTwo();
    routes["GET /migration/shelf"] = {
      ...shelf,
      boards: shelf.boards
        .map((day) => ({ ...day, songs: day.songs.filter((song) => !isGone(song)) }))
        .filter((day) => day.songs.length > 0),
    };
    send({ type: "state", state: "running", reason: null });
    await waitFor(() => {
      expect(one).not.toBeInTheDocument();
    });
  }

  test("if the song is gone, the focus goes to the nearest one of its board", async () => {
    await without("Tune 110, Paper Lanterns, waiting", ({ id }) => id === 110);
    expect(await spine("Tune 111, Paper Lanterns, waiting")).toHaveFocus();
  });

  test("and to the last one if there is none after it", async () => {
    await without("Tune 188, Paper Lanterns, waiting", ({ id }) => id >= 187 && id <= 188);
    expect(await spine("Tune 186, Paper Lanterns, waiting")).toHaveFocus();
  });

  test("without that board it goes to the heading", async () => {
    await without("Tune 110, Paper Lanterns, waiting", ({ id }) => id >= 105 && id <= 188);
    expect(await heading()).toHaveFocus();
  });

  test("a focus that is somewhere else stays there", async () => {
    const { routes } = server();
    open("/");
    await boards();
    const pause = screen.getByRole("button", { name: "Pause" });
    const one = await spine("Tune 110, Paper Lanterns, waiting");
    act(() => {
      one.focus();
      pause.focus();
    });
    routes["GET /migration/shelf"] = () => new Promise(() => undefined);
    send({ type: "song", id: 110, status: "moved" });
    await waitFor(() => {
      expect(one).not.toBeInTheDocument();
    });
    expect(pause).toHaveFocus();
  });
});

describe("as a list", () => {
  test("Show as a list gives a table with the same songs", async () => {
    server({ "GET /migration/shelf": withSong(103, { reason: "Removed from YouTube." }) });
    const { user } = open("/");
    await user.click(await screen.findByRole("button", { name: "Show as a list" }));
    const table = within(await screen.findByRole("table", { name: "Songs by day" }));
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(table.getAllByRole("columnheader").map((one) => one.textContent)).toEqual([
      "Day",
      "Title",
      "Artist",
      "State",
    ]);
    const rows = table.getAllByRole("row").slice(1);
    expect(rows).toHaveLength(292);
    expect(rows[100]).toHaveTextContent(/^TodayCreepRadioheadMoved$/);
    expect(rows[102]).toHaveTextContent(/FailedRemoved from YouTube\.$/);
    expect(screen.getByRole("button", { name: "Show as a shelf" })).toHaveFocus();
    expect(screen.getAllByRole("img", { name: "Spotify" })).toHaveLength(1);
  });

  // Browsers take the role of a table and its parts away when they are drawn as a grid.
  test("every part of the table says what it is", async () => {
    server();
    const { user } = open("/");
    await user.click(await screen.findByRole("button", { name: "Show as a list" }));
    const parts = [...document.querySelectorAll("table, thead, tbody, tr, th, td")];
    const roles = parts.map((one) => `${one.localName} ${one.getAttribute("role") ?? ""}`);
    expect([...new Set(roles)].sort()).toEqual([
      "table table",
      "tbody rowgroup",
      "td cell",
      "th columnheader",
      "th rowheader",
      "thead rowgroup",
      "tr row",
    ]);
  });

  test("the state of a song that needs the user leads to it", async () => {
    server();
    const { user } = open("/");
    await user.click(await screen.findByRole("button", { name: "Show as a list" }));
    const toReview = screen.getAllByRole("link", { name: "To review" });
    const failed = screen.getAllByRole("link", { name: "Failed" });
    expect([toReview.length, failed.length]).toEqual([4, 3]);
    expect(toReview.at(-1)).toHaveAttribute("href", "/needs-you#song-102");
    expect(failed.at(-1)).toHaveAttribute("href", "/needs-you#song-103");
  });

  test("the choice is remembered", async () => {
    server();
    const { user } = open("/");
    await user.click(await screen.findByRole("button", { name: "Show as a list" }));
    document.body.innerHTML = "";
    open("/");
    expect(await screen.findByRole("table")).toBeInTheDocument();
  });

  test("a browser that stores nothing shows the shelf", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    server();
    const { user } = open("/");
    await user.click(await screen.findByRole("button", { name: "Show as a list" }));
    expect(await screen.findByRole("table")).toBeInTheDocument();
  });
});

describe("on a phone", () => {
  test("the whole board is one button that opens it as a list", async () => {
    setWindow("phone");
    server();
    const { user } = open("/");
    const button = await screen.findByRole("button", {
      name: "Today 1 moved, 1 to review, 1 failed, 1 waiting",
    });
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(button).toHaveAttribute("aria-expanded", "false");
    await user.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    const rows = within(screen.getByRole("table", { name: "Today" }))
      .getAllByRole("row")
      .slice(1);
    expect(rows).toHaveLength(4);
    expect(rows[0]).toHaveTextContent("CreepRadioheadMoved");
    await user.click(button);
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});

describe("under the shelf", () => {
  test("when writes are the limit, the text names writes", async () => {
    server({ "GET /migration/shelf": { ...aShelfOnDayTwo(), limited_by: "writes" } });
    open("/");
    expect(
      await screen.findByText(/YouTube allows about 196 likes and playlist additions a day/),
    ).toBeVisible();
    expect(screen.queryByText(/search 100 times/)).not.toBeInTheDocument();
  });

  test("shows the finish date, the keep-Premium note and the open-once-a-day note", async () => {
    server();
    open("/");
    expect(await screen.findByText(/Expected to finish on Sat 26 Dec\./)).toBeVisible();
    expect(screen.getByText("Why about 84 a day?")).toBeVisible();
    expect(screen.getByText(/Keep Spotify Premium until the final check is done\./)).toBeVisible();
    expect(screen.getByText(/Open Segue once a day\./)).toBeVisible();
  });

  test("songs that were approved after the limit was used up go on tomorrow, though no board says so", async () => {
    const approved = {
      ...aShelf(["moved", "waiting"]),
      next: { starts_at: "2026-12-25T08:05:00Z", songs: 1 },
    };
    server({ "GET /migration/shelf": approved }, { waiting_for: "tomorrow" });
    open("/");
    expect(await heading()).toHaveTextContent(/^Today’s songs are done\. The next one starts /);
    expect(screen.getByText(/Open Segue once a day\./)).toBeVisible();
  });

  test("a move that ends today needs no advice for the days to come", async () => {
    server({ "GET /migration/shelf": aShelf(["moved", "waiting"]) });
    open("/");
    expect(await screen.findByText(/Keep Spotify Premium/)).toBeVisible();
    expect(screen.queryByText(/a day\?/)).not.toBeInTheDocument();
    expect(screen.queryByText(/once a day/)).not.toBeInTheDocument();
  });
});

describe("pausing", () => {
  test("Pause and Resume, without a question", async () => {
    const { asked, routes } = server();
    const paused = aMove({ state: "paused", test_passed: true });
    routes["POST /migration/pause"] = paused;
    routes["POST /migration/resume"] = aMove({ state: "running", test_passed: true });
    const { user } = open("/");
    await user.click(await screen.findByRole("button", { name: "Pause" }));
    expect(await heading()).toHaveTextContent("The move is paused.");
    expect(await heading()).toHaveFocus(); // the button is gone
    await user.keyboard("{Tab}");
    expect(screen.getByRole("button", { name: "Resume" })).toHaveFocus();
    await user.keyboard("{Enter}");
    await waitFor(async () => {
      expect(await heading()).toHaveTextContent("Today’s songs are moving.");
    });
    expect(asked.map((one) => one.route).filter((one) => one.startsWith("POST"))).toEqual([
      "POST /migration/pause",
      "POST /migration/resume",
    ]);
  });

  test("what the user does is read once, with the heading", async () => {
    const { routes } = server({
      "POST /migration/pause": aMove({ state: "paused", test_passed: true }),
    });
    const { user } = open("/");
    await user.click(await screen.findByRole("button", { name: "Pause" }));
    await waitFor(async () => {
      expect(await heading()).toHaveTextContent("The move is paused.");
    });
    await act(() => new Promise((done) => setTimeout(done, 50)));
    expect(await heading()).toHaveFocus();
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
    // On another device the move goes on. The page began with this title, and now it is news.
    routes["GET /migration"] = aMove({ state: "running", test_passed: true });
    send({ type: "state", state: "running", reason: null });
    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent("Today’s songs are moving.");
    });
  });

  test("a refusal is shown", async () => {
    server({ "POST /migration/pause": refuse(409, "Nothing is running that could be paused.") });
    const { user } = open("/");
    await user.click(await screen.findByRole("button", { name: "Pause" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Nothing is running that could be paused.",
    );
  });

  test("paused after sign-out says: Sign in to Google again to continue.", async () => {
    server(
      { "GET /connections": [spotify, { ...google, status: "expired" }] },
      { state: "paused", pause_reason: "signed_out" },
    );
    open("/");
    expect(await heading()).toHaveTextContent("Sign in to Google again to continue.");
    expect(screen.getByRole("link", { name: "Sign in to Google again" })).toHaveAttribute(
      "href",
      "/setup",
    );
    expect(screen.queryByRole("button", { name: "Resume" })).not.toBeInTheDocument();
  });

  test("a paused page that stays open asks for the new days when YouTube’s day begins", async () => {
    vi.useFakeTimers({ now: new Date("2026-12-24T07:58Z"), shouldAdvanceTime: true });
    const today = { ...limits, next_reset: "2026-12-24T08:05:00Z" };
    const { asked, routes } = server({ "GET /limits": today }, { state: "paused" });
    open("/");
    await boards();
    const reads = () =>
      ["GET /migration/shelf", "GET /limits"].map(
        (route) => asked.filter((one) => one.route === route).length,
      );
    const before = reads();
    const wait = (minutes: number) => act(() => vi.advanceTimersByTimeAsync(minutes * 60_000));

    await wait(6);
    expect(reads()).toEqual(before);

    const shelf = aShelfOnDayTwo();
    routes["GET /limits"] = limits;
    routes["GET /migration/shelf"] = {
      ...shelf,
      boards: shelf.boards.map((one, day) => ({
        ...one,
        kind: day < 2 ? "past" : day === 2 ? "today" : "planned",
      })),
    };
    await wait(2);
    expect(await board(/^Today, 84 waiting$/)).toBeInTheDocument();
    await wait(10);
    expect(reads()).toEqual(before.map((count) => count + 1));
  });
});

test("news that come by themselves are read out, the state at the start is not", async () => {
  const { routes } = server();
  open("/");
  await boards();
  const status = screen.getByRole("status");
  expect(status).toBeEmptyDOMElement();
  routes["GET /migration"] = aMove({
    state: "running",
    test_passed: true,
    waiting_for: "tomorrow",
  });
  send({ type: "state", state: "running", reason: null });
  await waitFor(() => {
    expect(status).toHaveTextContent(/^Today’s songs are done\. The next 84 start/);
  });
});

test("without the shelf the page says why", async () => {
  server({ "GET /migration/shelf": refuse(500, "Something went wrong inside Segue.") });
  open("/");
  expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong inside Segue.");
});
