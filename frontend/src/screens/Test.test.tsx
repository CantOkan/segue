import { act, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import type { Move, Shelf, SongTest } from "../api/client";
import {
  CHANGED,
  FakeEventSource,
  aMove,
  aPlaylist,
  aReadLibrary,
  aShelf,
  aSongTest,
  fakeApi,
  google,
  limits,
  onlyWith,
  refuse,
  spotify,
} from "../test/fakeApi";
import { open } from "../test/open";

const account_name = "Jane Doe";
const waiting = aShelf(["waiting", "waiting", "waiting", "waiting", "waiting", "waiting"]);
const added = aShelf(["moved", "moved", "moved", "moved", "moved", "waiting"]);
const roadTrip = { kind: "playlist", name: "Road trip", playlist_id: null } as const;

function server(move: Partial<Move> = {}, more: Record<string, unknown> = {}) {
  const fake = fakeApi({
    "GET /migration": aMove({ account_name, ...move }),
    "GET /connections": [spotify, google],
    "GET /library": aReadLibrary(),
    "GET /limits": limits,
    "GET /migration/shelf": waiting,
    "GET /migration/test": aSongTest(5),
    ...more,
  });
  const routes = () => fake.asked.map((one) => one.route);
  /** What the server does when the state changes: it tells every open page. */
  const change = (to: Partial<Move>, shelf?: Shelf, songTest?: SongTest) => {
    const now = aMove({ account_name, ...to });
    fake.routes["GET /migration"] = now;
    if (shelf) fake.routes["GET /migration/shelf"] = shelf;
    if (songTest) fake.routes["GET /migration/test"] = songTest;
    act(() => {
      FakeEventSource.send({ type: "state", state: now.state, reason: now.pause_reason });
    });
    return now;
  };
  return { ...fake, askedRoutes: routes, change };
}

const title = () => screen.getByRole("heading", { level: 1 }).textContent;
const button = (name: string | RegExp) => screen.findByRole("button", { name });
const rows = () =>
  within(screen.getByRole("list", { name: "The test songs" }))
    .getAllByRole("listitem")
    .map((one) => Array.from(one.children, (part) => part.textContent).join(" / "));

describe("before the test", () => {
  test("test button reads: Like 5 songs on YouTube", async () => {
    const { asked, routes } = server();
    const { user } = open("/test");
    const consent = await button("Like 5 songs on YouTube");
    expect(title()).toBe("Test with 5 songs first");
    expect(screen.getByRole("main")).toHaveTextContent("to the YouTube account Jane Doe.");
    expect(rows()).toEqual([1, 2, 3, 4, 5].map((n) => `Tune ${n} / Paper Lanterns`));
    routes["POST /migration/test"] = aMove({ account_name, state: "testing" });
    await user.click(consent);
    await waitFor(() => {
      expect(title()).toBe("Adding the test songs to YouTube");
    });
    expect(asked.filter((one) => one.route === "POST /migration/test")).toHaveLength(1);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1 })).toHaveFocus();
  });

  test("playlists that the test makes or fills are named", async () => {
    const songTest = aSongTest(5, [
      { kind: "liked", name: "Liked Songs", playlist_id: null, songs: [1, 2, 3, 4, 5] },
      { ...roadTrip, songs: [2] },
      { kind: "playlist", name: "Gym", playlist_id: "PL1", songs: [2, 4] },
    ]);
    server({}, { "GET /migration/test": songTest });
    open("/test");
    expect(
      await button("Like 5 songs, create 1 playlist and add songs to 1 existing one on YouTube"),
    ).toBeVisible();
    expect(screen.getByRole("main")).toHaveTextContent(
      "Some of these songs are in your playlists too, so Segue also creates “Road trip” and adds to “Gym”.",
    );
  });

  test("a playlist alone is named on the button", async () => {
    server({}, { "GET /migration/test": aSongTest(4, [{ ...roadTrip, songs: [1, 2, 3, 4] }]) });
    open("/test");
    expect(await button("Create “Road trip” with 4 songs on YouTube")).toBeVisible();
    expect(title()).toBe("Test with 4 songs first");
    expect(screen.getByRole("main")).not.toHaveTextContent("in your playlists too");
  });

  test("the page says what happens to a song Segue is not sure about, and what it cannot undo", async () => {
    server();
    open("/test");
    expect(
      await screen.findByText("If Segue isn’t sure about a song, it takes the next one."),
    ).toBeVisible();
    expect(screen.getByText(/^Segue never removes anything from YouTube/)).toBeVisible();
  });

  test("the song that is taken instead can be in chosen playlists", async () => {
    server({}, { "GET /library": aReadLibrary(aPlaylist(2, "Gym", { selected: true })) });
    open("/test");
    expect(
      await screen.findByText(
        "If Segue isn’t sure about a song, it takes the next one. If that song is in a playlist you chose, Segue creates or fills that playlist too.",
      ),
    ).toBeVisible();
  });

  test("nothing chosen leads back to the choice", async () => {
    server({}, { "GET /migration/test": aSongTest(0), "GET /migration/shelf": aShelf() });
    open("/test");
    expect(await screen.findByRole("link", { name: "Choose what to move" })).toHaveAttribute(
      "href",
      "/choose",
    );
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  test("with no song left there is only the check", async () => {
    server(
      {},
      {
        "GET /migration/test": aSongTest(0),
        "GET /migration/shelf": aShelf(["moved", "review"]),
      },
    );
    open("/test");
    expect(await button("Check what arrived")).toBeVisible();
  });

  test("a refusal stands above the button", async () => {
    server({}, { "POST /migration/test": refuse(409, "Read your Spotify library first.") });
    const { user } = open("/test");
    await user.click(await button("Like 5 songs on YouTube"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Read your Spotify library first.");
    expect(await button("Like 5 songs on YouTube")).toHaveFocus();
  });

  test("what another window has chosen is shown before anything starts", async () => {
    const { asked, routes } = server();
    const { user } = open("/test");
    const consent = await button("Like 5 songs on YouTube");
    const gym = { kind: "playlist", name: "Gym", playlist_id: null, songs: [6] } as const;
    routes["GET /migration/test"] = { songs: [6], places: [gym], version: "test-2" };
    routes["GET /library"] = aReadLibrary(aPlaylist(2, "Gym", { selected: true }));
    routes["POST /migration/test"] = onlyWith("test-2", aMove({ account_name, state: "testing" }));
    await user.click(consent);
    expect(await screen.findByRole("alert")).toHaveTextContent(CHANGED);
    // Together with the sentence, not after it.
    const other = screen.getByRole("button", { name: "Create “Gym” with 1 song on YouTube" });
    expect(rows()).toEqual(["Tune 6 / Paper Lanterns"]);
    expect(title()).toBe("Test with 1 song first");
    await user.click(other);
    await waitFor(() => {
      expect(title()).toBe("Adding the test songs to YouTube");
    });
    expect(
      asked.filter((one) => one.route === "POST /migration/test").map((one) => one.body),
    ).toEqual([{ version: "test-1" }, { version: "test-2" }]);
  });

  test("an ended access is asked for before the consent", async () => {
    server({}, { "GET /connections": [spotify, { ...google, status: "expired" }] });
    open("/test");
    expect(await screen.findByRole("link", { name: "Sign in to Google again" })).toHaveAttribute(
      "href",
      "/setup",
    );
    expect(screen.queryByRole("button", { name: /^Like/ })).not.toBeInTheDocument();
  });
});

describe("during the test", () => {
  test("the songs show their state in words, and events change it", async () => {
    server({ state: "testing" });
    open("/test");
    await screen.findByRole("list", { name: "The test songs" });
    expect(rows()[0]).toBe("Tune 1 / Paper Lanterns / Waiting");
    act(() => {
      FakeEventSource.send({ type: "song", id: 1, status: "moved" });
    });
    await waitFor(() => {
      expect(rows()[0]).toBe("Tune 1 / Paper Lanterns / Added");
    });
  });

  test("a song that goes to review is replaced, and the page says so", async () => {
    const { routes } = server({ state: "testing" });
    open("/test");
    await screen.findByRole("list", { name: "The test songs" });
    routes["GET /migration/test"] = { ...aSongTest(6), songs: [2, 3, 4, 5, 6] };
    routes["GET /migration/shelf"] = aShelf([
      "review",
      "waiting",
      "waiting",
      "waiting",
      "waiting",
      "waiting",
    ]);
    act(() => {
      FakeEventSource.send({ type: "song", id: 1, status: "review" });
    });
    await waitFor(() => {
      expect(rows()).toHaveLength(6);
    });
    expect(rows()[0]).toBe("Tune 1 / Paper Lanterns / Needs your choice later");
    expect(screen.getByRole("main")).toHaveTextContent(
      "Segue isn’t sure which video is right for 1 song, so it takes another one instead.",
    );
  });

  test.each([
    ["youtube", "YouTube asked Segue to slow down. It goes on by itself in a few minutes."],
    ["connection", "No connection to YouTube. Segue tries again every few minutes."],
  ] as const)("a wait for the %s is explained", async (what, sentence) => {
    server({ state: "testing", waiting_for: what });
    open("/test");
    expect(await screen.findByText(sentence)).toBeVisible();
  });

  test("a wait for tomorrow says when", async () => {
    vi.setSystemTime("2026-12-24T09:00Z"); // the day before the reset in every time zone
    server({ state: "testing", waiting_for: "tomorrow" });
    open("/test");
    expect(await screen.findByText(/^Today’s songs are done\. The next 5 start/)).toBeVisible();
  });
});

describe("the question", () => {
  const asked = { state: "test_check" } as const;

  test("asks for the songs that were added, with a link to Liked Music", async () => {
    server(asked, { "GET /migration/shelf": added });
    open("/test");
    expect(await button("No")).toBeVisible();
    expect(title()).toBe("Did these songs appear in YouTube Music?");
    expect(rows()).toHaveLength(5);
    expect(screen.getByRole("link", { name: /^Liked Music/ })).toHaveAttribute(
      "href",
      "https://music.youtube.com/playlist?list=LM",
    );
    expect(screen.getByRole("main")).toHaveTextContent(/can take a minute.*reload/);
    expect(screen.getByRole("button", { name: "Yes, they’re there" }).className).toBe(
      screen.getByRole("button", { name: "No" }).className,
    );
  });

  test("links to the playlist if the songs went only there", async () => {
    const place = { ...roadTrip, playlist_id: "PL123", songs: [1, 2, 3, 4, 5] };
    server(asked, {
      "GET /migration/shelf": added,
      "GET /migration/test": aSongTest(5, [place]),
    });
    open("/test");
    expect(await screen.findByRole("link", { name: /^“Road trip”/ })).toHaveAttribute(
      "href",
      "https://music.youtube.com/playlist?list=PL123",
    );
    expect(screen.queryByRole("link", { name: /Liked Music/ })).not.toBeInTheDocument();
  });

  test("links to every place that is needed to see all songs", async () => {
    server(asked, {
      "GET /migration/shelf": added,
      "GET /migration/test": aSongTest(5, [
        { kind: "liked", name: "Liked Songs", playlist_id: null, songs: [1, 2] },
        { ...roadTrip, playlist_id: "PL123", songs: [3, 4, 5] },
        { ...roadTrip, name: "Gym", playlist_id: "PL9", songs: [1] },
      ]),
    });
    open("/test");
    expect(await screen.findByRole("link", { name: /^Liked Music/ })).toBeVisible();
    expect(screen.getByRole("link", { name: /^“Road trip”/ })).toBeVisible();
    expect(screen.queryByRole("link", { name: /Gym/ })).not.toBeInTheDocument();
  });

  test("yes leads on to the start", async () => {
    const { asked: sent, routes } = server(asked, { "GET /migration/shelf": added });
    const { user } = open("/test");
    const ready = aMove({ account_name, state: "ready", test_passed: true });
    routes["POST /migration/test/answer"] = () => {
      routes["GET /migration"] = ready;
      return ready;
    };
    await user.click(await button("Yes, they’re there"));
    await waitFor(() => {
      expect(window.location.pathname).toBe("/start");
    });
    expect(sent.find((one) => one.route === "POST /migration/test/answer")?.body).toEqual({
      appeared: true,
    });
  });

  test("answering no shows what to check and offers: Test again", async () => {
    const { asked: sent, routes } = server(asked, { "GET /migration/shelf": added });
    const { user } = open("/test");
    const no = aMove({ account_name });
    routes["POST /migration/test/answer"] = () => {
      routes["GET /migration"] = no;
      return no;
    };
    await user.click(await button("No"));
    const again = await button("Test again");
    expect(sent.find((one) => one.route === "POST /migration/test/answer")?.body).toEqual({
      appeared: false,
    });
    const steps = within(screen.getByRole("list", { name: "What to check" }))
      .getAllByRole("listitem")
      .map((one) => one.textContent);
    expect(steps).toHaveLength(2);
    expect(steps[0]).toContain("Jane Doe");
    expect(steps[1]).toContain("“Show your liked music from YouTube”");
    expect(screen.getByRole("link", { name: "sign in to Google again" })).toHaveAttribute(
      "href",
      "/setup",
    );
    expect(screen.getByRole("main")).toHaveTextContent(
      "Testing again takes the next songs in your list. It will like 5 songs on YouTube.",
    );
    expect(
      screen.getByText("If Segue isn’t sure about a song, it takes the next one."),
    ).toBeVisible();
    expect(screen.getByRole("link", { name: "Change what to move" })).toHaveAttribute(
      "href",
      "/choose",
    );
    expect(screen.getByRole("heading", { level: 1 })).toHaveFocus();
    routes["POST /migration/test"] = aMove({ account_name, state: "testing" });
    await user.click(again);
    await waitFor(() => {
      expect(title()).toBe("Adding the test songs to YouTube");
    });
  });

  test("the second test says, too, that it can create a playlist", async () => {
    const { routes } = server(asked, {
      "GET /migration/shelf": added,
      "GET /library": aReadLibrary(aPlaylist(2, "Gym", { selected: true })),
    });
    const { user } = open("/test");
    routes["POST /migration/test/answer"] = () => {
      routes["GET /migration"] = aMove({ account_name });
      return aMove({ account_name });
    };
    await user.click(await button("No"));
    await button("Test again");
    expect(screen.getByRole("main")).toHaveTextContent(
      "If that song is in a playlist you chose, Segue creates or fills that playlist too.",
    );
  });

  test("the setting for likes is left out if nothing was liked", async () => {
    const place = { ...roadTrip, playlist_id: "PL123", songs: [1, 2, 3, 4, 5] };
    const { routes } = server(asked, {
      "GET /migration/shelf": added,
      "GET /migration/test": aSongTest(5, [place]),
    });
    const { user } = open("/test");
    routes["POST /migration/test/answer"] = () => {
      routes["GET /migration"] = aMove({ account_name });
      return aMove({ account_name });
    };
    await user.click(await button("No"));
    await button("Test again");
    expect(screen.getByRole("main")).not.toHaveTextContent("liked music from YouTube");
  });

  test("an answer that does not get through can be given again", async () => {
    server(asked, {
      "GET /migration/shelf": added,
      "POST /migration/test/answer": refuse(500, "Something went wrong inside Segue."),
    });
    const { user } = open("/test");
    await user.click(await button("No"));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Something went wrong inside Segue.",
    );
    expect(title()).toBe("Did these songs appear in YouTube Music?");
  });

  test("if no song could be added there is nothing to look for", async () => {
    const { asked: sent, routes } = server(asked, {
      "GET /migration/shelf": aShelf(["review", "failed", "waiting"]),
      "GET /migration/test": aSongTest(0),
    });
    const { user } = open("/test");
    const others = await button("Test with other songs");
    expect(title()).toBe("None of these songs could be added");
    expect(rows()).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Yes, they’re there" })).not.toBeInTheDocument();
    routes["POST /migration/test/answer"] = aMove({ account_name });
    routes["GET /migration/test"] = { ...aSongTest(1), songs: [3] };
    await user.click(others);
    // Other songs need a consent of their own.
    await waitFor(() => {
      expect(title()).toBe("Test with 1 song first");
    });
    expect(sent.filter((one) => one.route.startsWith("POST")).map((one) => one.body)).toEqual([
      { appeared: false },
    ]);
  });

  test("without other songs the move goes on", async () => {
    const { asked: sent, routes } = server(asked, {
      "GET /migration/shelf": aShelf(["review", "failed"]),
      "GET /migration/test": aSongTest(0),
    });
    const { user } = open("/test");
    const ready = aMove({ account_name, state: "ready", test_passed: true });
    routes["POST /migration/test/answer"] = () => {
      routes["GET /migration"] = ready;
      return ready;
    };
    await user.click(await button("Continue"));
    await waitFor(() => {
      expect(window.location.pathname).toBe("/start");
    });
    expect(sent.find((one) => one.route.endsWith("answer"))?.body).toEqual({ appeared: true });
  });
});

describe("a paused test", () => {
  test("shows the reason and can be resumed", async () => {
    const { routes } = server({ state: "paused", pause_reason: "busy" });
    const { user } = open("/test");
    expect(await screen.findByText(/YouTube didn’t respond/)).toBeVisible();
    expect(title()).toBe("The test is paused");
    routes["POST /migration/resume"] = aMove({ account_name, state: "testing" });
    await user.click(await button("Resume"));
    await waitFor(() => {
      expect(title()).toBe("Adding the test songs to YouTube");
    });
  });

  test("after a sign-out Google comes first", async () => {
    const { routes, change } = server(
      { state: "paused", pause_reason: "signed_out" },
      { "GET /connections": [spotify, { ...google, status: "expired" }] },
    );
    open("/test");
    expect(await screen.findByRole("link", { name: "Sign in to Google again" })).toBeVisible();
    expect(screen.getByText("Access to Google has ended.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Resume" })).not.toBeInTheDocument();
    routes["GET /connections"] = [spotify, google];
    change({ state: "paused", pause_reason: "signed_out" });
    expect(await button("Resume")).toBeVisible();
    expect(screen.getByText("You’re signed in to Google again.")).toBeVisible();
    expect(screen.queryByRole("link", { name: /Sign in/ })).not.toBeInTheDocument();
  });
});

test.each(["ready", "running", "finished"] as const)("while %s there is no test", async (state) => {
  server({ state, test_passed: true });
  open("/test");
  await waitFor(() => {
    expect(window.location.pathname).not.toBe("/test");
  });
});

test("without an answer the page says why", async () => {
  server({}, { "GET /migration/test": refuse(500, "Something went wrong inside Segue.") });
  open("/test");
  expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong inside Segue.");
});
