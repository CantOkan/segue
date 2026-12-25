import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { ByHandItem, Library, Move, Report, Shelf } from "../api/client";
import { queries } from "../api/queries";
import {
  FakeEventSource,
  aLibrary,
  aMove,
  aPlaylist,
  aReport,
  aReviewSong,
  aShelf,
  anItem,
  fakeApi,
  google,
  likes,
  limits,
  refuse,
  spotify,
} from "../test/fakeApi";
import { open } from "../test/open";

const CANCEL = "You can cancel Spotify Premium now.";
const KEEP = "Keep Spotify Premium for now:";
const REMOVE = "Remove access and data";
const GOOGLE_PAGE = "https://security.google.com/settings/security/permissions";

function finished(report: Partial<Report> = {}, more: Partial<Move> = {}): Move {
  return aMove({
    state: "finished",
    test_passed: true,
    finished_at: "2027-01-02T12:05:00Z",
    report: aReport(report),
    ...more,
  });
}

/** The songs of the shelf, and a report that fits them. */
function server(
  shelf: Shelf,
  report: Partial<Report> = {},
  { connections = [spotify, google], ...more }: Record<string, unknown> = {},
) {
  const skipped = shelf.boards.flatMap((one) => one.songs).filter((s) => s.status === "skipped");
  return fakeApi({
    "GET /migration": finished({
      songs_moved: shelf.moved,
      songs_total: shelf.total,
      songs_skipped: skipped.length,
      ...report,
    }),
    "GET /migration/shelf": shelf,
    "GET /connections": connections,
    "GET /by-hand": [],
    "GET /library": aLibrary({ chosen: true }),
    "GET /limits": limits,
    "GET /review": [],
    "GET /failures": [],
    ...more,
  });
}

/** What the server says from the clean-up on. */
function cleanedUp(moved: number, total: number, report: Partial<Report> = {}, restart = false) {
  return {
    "GET /migration": finished(
      { songs_moved: moved, songs_total: total, access_revoked: true, ...report },
      { cleaned_up: true, restart_needed: restart },
    ),
    "GET /migration/shelf": { ...aShelf(), moved, total, finishes_at: null },
    "GET /connections": [
      { ...spotify, status: null, account_name: null, has_keys: false },
      { ...google, status: null, account_name: null, has_keys: false },
    ],
  };
}

const title = () => screen.findByRole("heading", { level: 1 });
const verdict = (name: string) => screen.queryByRole("heading", { level: 2, name });
const button = (name: string) => screen.getByRole("button", { name });

test("Finished shows songs moved, songs left with reasons, and whether Spotify was checked again", async () => {
  const shelf = aShelf(["moved", "failed", "moved", "review", "skipped", "review"]);
  const failed = shelf.boards[0]?.songs[1];
  if (failed) failed.reason = "Removed from YouTube.";
  server(shelf, { spotify_checked: false });
  open("/");
  expect(await title()).toHaveTextContent("2 of 6 songs are in YouTube Music.");
  expect(window.location.pathname).toBe("/finished");
  expect(screen.getByText(/^Segue could not read Spotify again/)).toBeVisible();
  const left = within(screen.getByRole("region", { name: "The 4 songs that are left" }));
  expect(left.getByRole("img", { name: "Spotify" })).toBeVisible();
  const rows = (reason: string) =>
    within(left.getByRole("list", { name: reason }))
      .getAllByRole("listitem")
      .map((row) => row.textContent);
  expect(rows("Segue is not sure which video is right.")).toEqual([
    "Tune 4 Paper Lanterns",
    "Tune 6 Paper Lanterns",
  ]);
  expect(rows("Removed from YouTube.")).toEqual(["Tune 2 Paper Lanterns"]);
  expect(rows("Skipped by you.")).toEqual(["Tune 5 Paper Lanterns"]);
  expect(left.getByRole("link", { name: "Tune 5" })).toHaveAttribute("href", "/needs-you#song-5");
});

test("Finished says Spotify can be cancelled only when nothing is waiting, in review or failed", async () => {
  server(aShelf(["moved", "moved", "moved"]));
  open("/finished");
  expect(await title()).toHaveTextContent("All 3 songs are in YouTube Music.");
  expect(verdict(CANCEL)).toBeVisible();
  expect(
    screen.getByText(/read Spotify once more and found nothing new in the lists you moved/),
  ).toBeVisible();
  expect(screen.queryByText(KEEP)).not.toBeInTheDocument();
  expect(screen.queryByRole("region", { name: /left/ })).not.toBeInTheDocument();

  for (const [status, reason] of [
    ["waiting", "1 song has not been moved yet."],
    ["review", "1 song needs your choice."],
    ["failed", "1 song could not be moved."],
  ] as const) {
    cleanup();
    server(aShelf(["moved", "moved", status]));
    open("/finished");
    expect(await title()).toHaveTextContent("2 of 3 songs are in YouTube Music.");
    expect(verdict(KEEP)).toBeVisible();
    expect(screen.getByText(reason)).toBeVisible();
    expect(screen.queryByText(CANCEL)).not.toBeInTheDocument();
  }
});

describe("Spotify can be cancelled", () => {
  test("if the user has skipped all that is left", async () => {
    server(aShelf(["moved", "moved", "skipped"]));
    open("/finished");
    expect(await title()).toHaveTextContent("2 of 3 songs are in YouTube Music.");
    expect(verdict(CANCEL)).toBeVisible();
    expect(screen.getByText("The song that is left is one you skipped.")).toBeVisible();
  });

  test("but an older answer is not enough to say so", async () => {
    const all = aShelf(["moved", "moved", "moved"]);
    const { routes } = server(all);
    const { user, queries: client } = open("/finished");
    await title();
    expect(verdict(CANCEL)).toBeVisible();
    await user.click(screen.getByRole("link", { name: "Settings" }));
    // Meanwhile a check has found that one is gone. The page still has the old answers.
    let answer: (shelf: Shelf) => void = () => undefined;
    routes["GET /migration/shelf"] = () => new Promise<Shelf>((resolve) => (answer = resolve));
    routes["GET /migration"] = finished({ songs_moved: 2, missing: 1 });
    await user.click(screen.getByRole("link", { name: "Segue" }));
    await waitFor(() => {
      expect(client.isFetching(queries.shelf)).toBe(1);
    });
    expect(screen.queryByText(CANCEL)).not.toBeInTheDocument();
    act(() => {
      answer(aShelf(["moved", "moved", "failed"]));
    });
    expect(await screen.findByText(/^1 song was moved, but is not on YouTube/)).toBeVisible();
    expect(verdict(KEEP)).toBeVisible();
  });
});

describe("what is left for the user", () => {
  const things = [
    anItem("album", "One"),
    anItem("album", "Two"),
    anItem("album", "Three", { done: true }),
  ];
  const old = aPlaylist(2, "Old", { songs: 12 });
  const library = aLibrary({
    chosen: true,
    lists: [{ ...likes, selected: true }, old, aPlaylist(3, "Late", { added_later: true })],
  });
  const goesBefore = (first: Element, second: Element) => {
    expect(first.compareDocumentPosition(second)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  };

  test("stands under the sentence, and stops nothing", async () => {
    server(
      aShelf(["moved", "skipped"]),
      { new_from_spotify: 1, new_by_hand: 2 },
      { "GET /by-hand": things, "GET /library": library },
    );
    open("/finished");
    await title();
    const sentence = screen.getByRole("heading", { name: CANCEL });
    const toAdd = screen.getByRole("link", { name: "2 things are left for you to add yourself." });
    expect(toAdd).toHaveAttribute("href", "/by-hand");
    expect(sentence.nextElementSibling).toContainElement(toAdd);
    expect(screen.getByText(/You left out 1 playlist with 12 songs\.$/)).toBeVisible();
    goesBefore(toAdd, screen.getByRole("heading", { name: "The song that is left" }));
    const news = screen.getByRole("link", { name: "2 more things that only you can add" });
    expect(news).toHaveAttribute("href", "/by-hand");
    expect(news.parentElement).toHaveTextContent(
      /found 1 new song, which is counted here too, and 2 more things that only you can add\. Then/,
    );
    expect(news.parentElement).toHaveClass("lead");
  });

  test("stands under the reasons too", async () => {
    server(aShelf(["moved", "review"]), {}, { "GET /by-hand": things, "GET /library": library });
    open("/finished");
    await title();
    const toAdd = screen.getByRole("link", { name: /^2 things are left/ });
    goesBefore(screen.getByText("1 song needs your choice."), toAdd);
    expect(screen.getByText("You left out 1 playlist with 12 songs.")).toBeVisible();
  });

  test("a list that Segue could not read in full says how to settle it", async () => {
    const note = anItem("playlist", "Mix: some entries may be missing", {
      cause: "problem",
      tick_settles: true,
    });
    const inPart = { spotify_checked: false, read_in_part: ["playlist" as const] };
    server(aShelf(["moved"]), inPart, { "GET /by-hand": [note] });
    open("/finished");
    await title();
    expect(verdict(KEEP)).toBeVisible();
    const reason = screen.getByText(/^Not all of Spotify could be read again\./);
    expect(reason).toHaveTextContent(
      "In 1 list, Spotify says that there is more than it shows. Compare it yourself and tick it off, then check again. That settles it.",
    );
    expect(within(reason).getByRole("link")).toHaveAttribute("href", "/by-hand");
    expect(button("Check again")).toBeVisible();
  });

  test("has a way to the list also when all of it is ticked off", async () => {
    const ticked = things.map((one) => ({ ...one, done: true }));
    server(aShelf(["moved"]), {}, { "GET /by-hand": ticked });
    open("/finished");
    await title();
    expect(
      screen.getByRole("link", { name: "You have ticked off everything you had to add yourself." }),
    ).toHaveAttribute("href", "/by-hand");

    cleanup();
    server(aShelf(["moved"]));
    open("/finished");
    await title();
    expect(screen.queryByRole("link", { name: /yourself/ })).not.toBeInTheDocument();
  });

  test("is not guessed: the page waits for all of it, or says what went wrong", async () => {
    const { routes } = server(aShelf(["moved"]));
    let answer: (library: Library) => void = () => undefined;
    routes["GET /library"] = () => new Promise<Library>((resolve) => (answer = resolve));
    const { queries: client } = open("/finished");
    await waitFor(() => {
      expect(client.getQueryState(queries.byHand.queryKey)?.status).toBe("success");
      expect(client.getQueryState(queries.shelf.queryKey)?.status).toBe("success");
    });
    expect(screen.queryByText(CANCEL)).not.toBeInTheDocument();
    act(() => {
      answer(library);
    });
    expect(await screen.findByText(CANCEL)).toBeVisible();
    for (const route of ["GET /library", "GET /by-hand"]) {
      cleanup();
      server(aShelf(["moved"]), {}, { [route]: refuse(500, "Something went wrong.") });
      open("/finished");
      expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong.");
      expect(screen.queryByText(CANCEL)).not.toBeInTheDocument();
    }
  });
});

describe("the user's own list of songs", () => {
  const TO_KEEP = "Your list of songs is here to keep: download it as JSON or download it as CSV.";
  const file = (format: RegExp) => screen.getByRole("link", { name: format }).getAttribute("href");

  test.each([
    ["is offered before Spotify is cancelled", CANCEL, server.bind(null, aShelf(["moved"]))],
    ["is offered when songs are left, too", KEEP, server.bind(null, aShelf(["moved", "failed"]))],
    // Then it stands with what the clean-up has left, so not twice.
    [
      "is offered once after the clean-up",
      CANCEL,
      server.bind(null, aShelf(), {}, cleanedUp(3, 3)),
    ],
  ])("%s", async (_, sentence, serve) => {
    serve();
    open("/finished");
    await title();
    expect(verdict(sentence)).toBeVisible();
    const links = screen.getAllByRole("link", { name: /^download it/ });
    expect(links).toHaveLength(2);
    expect(links[0]?.closest("p")).toHaveTextContent(TO_KEEP);
    expect(file(/as JSON$/)).toBe("/api/library/export?format=json");
    expect(file(/as CSV$/)).toBe("/api/library/export?format=csv");
  });
});

describe("Check again", () => {
  test("is offered when a check did not happen, and first says what it can add", async () => {
    const { routes, asked } = server(aShelf(["moved", "moved", "moved"]), {
      spotify_checked: false,
    });
    const checking = aMove({ state: "checking", test_passed: true });
    routes["POST /migration/start"] = checking;
    const { user } = open("/finished");
    await title();
    expect(screen.getByText("Spotify was not read again.")).toBeVisible();
    const what = screen.getByText(/also adds what is new on Spotify.*if you chose every playlist/);
    const check = button("Check again");
    expect(check).toHaveClass("main");
    expect(what.compareDocumentPosition(check)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    routes["GET /migration"] = checking;
    await user.click(check);
    expect(asked).toContainEqual({ route: "POST /migration/start", body: undefined });
    await waitFor(() => {
      expect(window.location.pathname).toBe("/");
    });
    expect(await title()).toHaveTextContent("Checking that everything arrived.");
  });

  test.each([
    ["Spotify", [{ ...spotify, status: "expired" as const }, google]],
    ["Google", [spotify, { ...google, status: "expired" as const }]],
  ])("needs access to %s", async (name, connections) => {
    server(aShelf(["moved"]), { spotify_checked: false }, { connections });
    open("/finished");
    expect(await screen.findByText(`Access to ${name} has ended.`)).toBeVisible();
    expect(screen.getByRole("link", { name: `Sign in to ${name} again` })).toHaveAttribute(
      "href",
      "/setup",
    );
    expect(screen.queryByRole("button", { name: "Check again" })).not.toBeInTheDocument();
  });

  test("is not needed while songs need a choice: a check follows by itself", async () => {
    server(aShelf(["moved", "review"]), {}, { "GET /review": [aReviewSong(2)] });
    const { user } = open("/finished");
    await title();
    expect(screen.queryByRole("button", { name: "Check again" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("link", { name: "Choose videos" }));
    expect(window.location.pathname).toBe("/needs-you");
    expect(await title()).toHaveTextContent("1 song needs your choice");
    await user.click(screen.getByRole("link", { name: "Result" }));
    expect(await title()).toHaveTextContent("1 of 2 songs is in YouTube Music.");
  });

  test("says why it was refused", async () => {
    server(
      aShelf(["moved"]),
      {},
      { "POST /migration/start": refuse(409, "Sign in to YouTube again.") },
    );
    const { user } = open("/finished");
    await title();
    await user.click(button("Check again"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Sign in to YouTube again.");
  });
});

describe("the end of the access", () => {
  const dialog = async () => within(await screen.findByRole("dialog"));

  test("Remove access and data asks first and says what is deleted", async () => {
    const { asked } = server(aShelf(["moved", "moved", "skipped"]));
    const { user } = open("/finished");
    await title();
    expect(screen.getByText(/30 days at most/)).toBeVisible();
    await user.click(button(REMOVE));
    const ask = await dialog();
    expect(ask.getByRole("heading")).toHaveTextContent("Remove access and data?");
    // The focus is on a button, so a screen reader needs to know that there is more to read.
    expect(screen.getByRole("dialog")).toHaveAccessibleDescription(/ends the move.*Deleted.*Kept/);
    expect(ask.getByText(/^This ends the move for good/)).toBeVisible();
    expect(ask.getByText(/The song that is left goes onto your list/)).toBeVisible();
    expect(ask.getByText(/your sign-ins.*everything that came from YouTube/)).toBeVisible();
    expect(ask.getByText(/your list of songs.*add yourself.*download/)).toBeVisible();
    expect(ask.queryByText(/data folder/)).not.toBeInTheDocument(); // this move is over
    const keep = ask.getByRole("button", { name: "Keep them" });
    expect(keep).toHaveFocus();
    await user.click(keep);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(button(REMOVE)).toHaveFocus();
    expect(asked.map((one) => one.route)).not.toContain("POST /finish");
  });

  test("after a yes the page says that it is done", async () => {
    const { routes, asked } = server(aShelf(["moved", "moved", "skipped"]));
    routes["GET /migration"] = finished(
      { songs_moved: 2, songs_skipped: 1 },
      { account_name: "Jane Doe" },
    );
    routes["POST /finish"] = () => {
      Object.assign(routes, cleanedUp(2, 3, { songs_skipped: 1 }));
      return { google_access_revoked: true, restart_needed: false };
    };
    routes["GET /by-hand"] = [];
    const { user } = open("/finished");
    await title();
    await user.click(button(REMOVE));
    await user.click((await dialog()).getByRole("button", { name: REMOVE }));
    const done = await screen.findByRole("heading", { name: "Access and data are removed" });
    await waitFor(() => {
      expect(done).toHaveFocus();
    });
    expect(asked.filter((one) => one.route === "POST /finish")).toHaveLength(1);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(
      screen.getByText(/^Google has confirmed the end of the access for ‘Jane Doe’\./),
    ).toBeVisible();
    expect(screen.queryByRole("button", { name: REMOVE })).not.toBeInTheDocument();
    expect(await title()).toHaveTextContent("2 of 3 songs are in YouTube Music.");
    expect(verdict(CANCEL)).toBeVisible(); // it was so before, and nothing has changed
    expect(screen.queryByRole("button", { name: "Check again" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /^Needs you/ })).not.toBeInTheDocument();
  });

  test("a refusal is shown in the dialog", async () => {
    const busy = "The worker is still finishing its last step. Try again in a minute.";
    server(aShelf(["moved"]), {}, { "POST /finish": refuse(409, busy) });
    const { user } = open("/finished");
    await title();
    await user.click(button(REMOVE));
    const ask = await dialog();
    await user.click(ask.getByRole("button", { name: REMOVE }));
    expect(await ask.findByRole("alert")).toHaveTextContent(busy);
  });

  test("a second click asks for nothing", async () => {
    const { routes, asked } = server(aShelf(["moved"]));
    routes["POST /finish"] = () => new Promise(() => undefined);
    const { user } = open("/finished");
    await title();
    await user.click(button(REMOVE));
    const ask = await dialog();
    await user.click(ask.getByRole("button", { name: REMOVE }));
    await user.click(ask.getByRole("button", { name: "Removing access and data" }));
    expect(asked.filter((one) => one.route === "POST /finish")).toHaveLength(1);
  });
});

describe("after the clean-up", () => {
  const missing = [1, 2].map((id) => anItem("song", `Tune ${id}`, { cause: "not_moved" }));
  const skipped = anItem("song", "Tune 3", { cause: "skipped" });
  const lists = [{ ...likes, songs: 1 }, aPlaylist(2, "Mix", { selected: true })];

  test("songs that were not moved are on the by-hand list until they are ticked off", async () => {
    const { routes } = server(
      aShelf(),
      {},
      {
        ...cleanedUp(4, 7, { songs_skipped: 1 }),
        "GET /by-hand": [...missing, skipped],
        "GET /library": aLibrary({ chosen: true, lists }),
      },
    );
    const { user } = open("/finished");
    expect(await title()).toHaveTextContent("4 of 7 songs are in YouTube Music.");
    expect(verdict(KEEP)).toBeVisible();
    expect(
      screen.getByText("2 songs are not in YouTube Music, and you haven’t ticked them off yet."),
    ).toBeVisible();
    expect(
      screen.getByText("You also skipped 1 song. You left out your 1 liked song."),
    ).toBeVisible();
    expect(screen.queryByRole("link", { name: /Choose/ })).not.toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: /^3 things are left for you to add/ }));
    expect(window.location.pathname).toBe("/by-hand");
    await title();
    for (const item of missing) {
      const done = { ...item, done: true };
      routes[`POST /by-hand/${item.id}`] = done;
      await user.click(screen.getByRole("checkbox", { name: new RegExp(item.name) }));
      routes["GET /by-hand"] = (routes["GET /by-hand"] as ByHandItem[]).map((one) =>
        one.id === item.id ? done : one,
      );
    }
    await user.click(screen.getByRole("link", { name: "Result" }));
    expect(await screen.findByRole("heading", { name: CANCEL })).toBeVisible();
    expect(await title()).toHaveTextContent("4 of 7 songs are in YouTube Music.");
    expect(
      screen.getByText(
        "You added 2 songs yourself. The song that is left is one you skipped. You left out your 1 liked song.",
      ),
    ).toBeVisible();
    expect(screen.getByRole("link", { name: /^1 thing is left for you to add/ })).toBeVisible();
  });

  test("a move that ended halfway claims nothing, and says that no check can follow", async () => {
    const report = { spotify_checked: false, youtube_checked: false };
    const byHand = missing.map((item) => ({ ...item, done: true }));
    server(aShelf(), {}, { ...cleanedUp(244, 246, report), "GET /by-hand": byHand });
    open("/finished");
    expect(await title()).toHaveTextContent("244 of 246 songs were added to YouTube Music.");
    expect(screen.getByText(/^The move ended before its final check/)).toBeVisible();
    expect(verdict(KEEP)).toBeVisible();
    expect(screen.getByText(/^Spotify was not read again, and Segue can’t/)).toBeVisible();
    expect(screen.getByText(/^YouTube was not compared.*, and Segue can’t/)).toBeVisible();
    // Nothing is left on the list, but a tick there by mistake can still be taken back.
    expect(screen.getByRole("link", { name: "You added 2 songs yourself." })).toHaveAttribute(
      "href",
      "/by-hand",
    );
    expect(screen.queryByText(CANCEL)).not.toBeInTheDocument();
  });

  test("Google did not confirm it", async () => {
    server(aShelf(), {}, cleanedUp(3, 3, { access_revoked: false }));
    open("/finished");
    await screen.findByRole("heading", { name: "Google hasn’t confirmed that the access is over" });
    expect(screen.getByText(/^Segue has deleted its sign-in\. To be sure, remove/)).toBeVisible();
  });

  test.each([
    [true, "Google has confirmed the end of the access for the account that was connected."],
    [false, "Segue has deleted its sign-in. To be sure, remove Segue at Google too."],
    [null, "Segue had no access to Google that it could end."],
  ])("the lists of Google and Spotify are always there (%s)", async (answer, sentence) => {
    server(aShelf(), {}, cleanedUp(3, 3, { access_revoked: answer }));
    open("/finished");
    const google = await screen.findByRole("link", {
      name: /^See all apps with access to your Google account/,
    });
    expect(google).toHaveAttribute("href", GOOGLE_PAGE);
    expect(google.closest("p")).toHaveTextContent(sentence);
    const its = screen.getByRole("link", {
      name: /^See all apps with access to your Spotify account/,
    });
    expect(its).toHaveAttribute("href", "https://www.spotify.com/account/apps/");
    expect(its.closest("p")).toHaveTextContent(
      "At Spotify, the permission stays until you remove it.",
    );
  });

  test("Segue was never signed in to Google", async () => {
    const cleaned = cleanedUp(0, 3, { access_revoked: null });
    cleaned["GET /migration"].test_passed = false;
    server(aShelf(), {}, cleaned);
    const { user } = open("/finished");
    expect(await screen.findByText(/had no access to Google/)).toBeVisible();
    expect(screen.queryByText(/confirmed/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("link", { name: "Settings" }));
    await user.click(screen.getByRole("link", { name: "Result" }));
    expect(await title()).toHaveTextContent("None of the 3 songs are in YouTube Music.");
  });

  test("a restart finishes it", async () => {
    server(aShelf(), {}, cleanedUp(3, 3, {}, true));
    open("/finished");
    expect(await screen.findByText("Restart Segue to finish deleting.")).toBeVisible();
    expect(screen.queryByText(/are removed/)).not.toBeInTheDocument();
  });
});

test("a move that goes on is not finished", async () => {
  const { routes } = server(aShelf(["moved", "review"]));
  open("/finished");
  await title();
  routes["GET /migration"] = aMove({ state: "running", test_passed: true });
  act(() => {
    FakeEventSource.send({ type: "state", state: "running", reason: null });
  });
  await waitFor(() => {
    expect(window.location.pathname).toBe("/");
  });
  expect(await title()).toHaveTextContent("Today’s songs are moving.");
});

test("without an answer the page says why", async () => {
  server(
    aShelf(),
    {},
    { "GET /migration/shelf": refuse(500, "Something went wrong inside Segue.") },
  );
  open("/finished");
  expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
  expect(screen.queryByText(CANCEL)).not.toBeInTheDocument();
});
