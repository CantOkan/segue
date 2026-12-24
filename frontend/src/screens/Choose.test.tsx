import { act, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { Library, MoveState, PlanRequest } from "../api/client";
import {
  FakeEventSource,
  aLibrary,
  aMove,
  aPlan,
  aPlaylist,
  aReadLibrary,
  aSongTest,
  aShelf,
  fakeApi,
  google,
  likes,
  limits,
  planner,
  refuse,
  spotify,
} from "../test/fakeApi";
import { open } from "../test/open";

const roadTrip = aPlaylist(2, "Road trip", { songs: 64, same_name: true });
const sunday = aPlaylist(3, "Sunday morning", { songs: 38 });
const weekly = aPlaylist(4, "Discover Weekly", { songs: 0, movable: "made_by_spotify" });
const wedding = aPlaylist(5, "Deniz’s wedding", { songs: 0, movable: "made_by_other" });
const everything = aReadLibrary(roadTrip, weekly, sunday, wedding);

function server(library: Library = everything, more: Record<string, unknown> = {}) {
  const fake = fakeApi({
    "GET /migration": aMove({ account_name: "Jane Doe" }),
    "GET /connections": [spotify, google],
    "GET /library": library,
    "GET /by-hand": [],
    "GET /limits": limits,
    "GET /migration/test": aSongTest(5),
    "GET /migration/shelf": aShelf(["waiting", "waiting"]),
    "POST /plan": planner(library),
    ...more,
  });
  const plans = () =>
    fake.asked.filter((one) => one.route === "POST /plan").map((one) => one.body as PlanRequest);
  return { ...fake, plans, lastPlan: () => plans().at(-1) };
}

const box = (name: string | RegExp) => screen.findByRole("checkbox", { name });
/** What is read out is on the page a second time. */
const progress = (text: string) => screen.findByText(text, { selector: "p" });
const estimate = () => screen.findByRole("region", { name: "What this choice means" });
const browserSpeaks = (...languages: string[]) => {
  vi.spyOn(navigator, "languages", "get").mockReturnValue(languages);
};

beforeEach(() => {
  browserSpeaks("en");
});
afterEach(() => {
  vi.useRealTimers();
});

describe("the lists", () => {
  test("at first everything that can be moved is ticked, and the estimate says what that means", async () => {
    const { lastPlan } = server();
    open("/choose");
    expect(await box(/^Liked songs/)).toBeChecked();
    expect(await box(/^Road trip/)).toBeChecked();
    expect(await box(/^Sunday morning/)).toBeChecked();
    const bar = await estimate();
    await waitFor(() => {
      expect(bar).toHaveTextContent(
        "This will take about 14 days. 1,000 likes, 1 new playlist, 1 existing one. YouTube lets each person search 100 times a day, and some songs need two searches, so about 84 songs move each day.",
      );
    });
    expect(lastPlan()).toEqual({
      lists: [
        { id: 1, mode: "new" },
        { id: 2, mode: "append" },
        { id: 3, mode: "new" },
      ],
      first: [],
      country: null,
    });
  });

  test("likes come first, then playlists in Spotify’s order, then what cannot be moved", async () => {
    server();
    open("/choose");
    await box(/^Liked songs/);
    const lists = within(screen.getByRole("list", { name: "Your Spotify library" }));
    const names = lists
      .getAllByRole<HTMLInputElement>("checkbox")
      .map((one) => one.labels?.[0]?.textContent.trim());
    expect(names).toEqual([
      "Liked songs 1,000 songs",
      "Road trip 64 songs",
      "Sunday morning 38 songs",
      "Discover Weekly",
      "Deniz’s wedding",
    ]);
  });

  test("the titles come with the logo of Spotify", async () => {
    server();
    open("/choose");
    await box(/^Liked songs/);
    expect(screen.getAllByRole("img", { name: "Spotify" })).toHaveLength(1);
  });

  test("a saved choice is shown as it was", async () => {
    const saved = {
      ...aReadLibrary(
        { ...roadTrip, selected: true, mode: "new" },
        { ...sunday, selected: true, mode: "append", same_name: true },
      ),
      chosen: true,
      first: [3],
      country: "TR",
    } satisfies Library;
    const { lastPlan } = server(saved);
    open("/choose");
    expect(await box(/^Liked songs/)).not.toBeChecked();
    expect(await box(/^Road trip 64 songs/)).toBeChecked();
    expect(screen.getByLabelText("Country of your YouTube account")).toHaveValue("TR");
    await waitFor(() => {
      expect(lastPlan()).toEqual({
        lists: [
          { id: 2, mode: "new" },
          { id: 3, mode: "append" },
        ],
        first: [3],
        country: "TR",
      });
    });
  });

  test("estimate updates when a playlist is unticked", async () => {
    const { lastPlan } = server();
    const { user } = open("/choose");
    const bar = await estimate();
    await waitFor(() => {
      expect(bar).toHaveTextContent("1,000 likes, 1 new playlist, 1 existing one.");
    });
    await user.click(await box(/^Sunday morning/));
    await waitFor(() => {
      expect(bar).toHaveTextContent("1,000 likes, 1 existing playlist.");
    });
    expect(bar).toHaveTextContent("This will take about 13 days.");
    expect(lastPlan()?.lists.map((one) => one.id)).toEqual([1, 2]);
  });

  test("a new estimate is read out soon after the last change", async () => {
    server();
    const { user } = open("/choose");
    await box(/^Sunday morning/);
    const status = screen.getByRole("status");
    await waitFor(() => {
      expect(status).toHaveTextContent(
        "This will take about 14 days. 1,000 likes, 1 new playlist, 1 existing one.",
      );
    });
    await user.click(await box(/^Sunday morning/));
    await waitFor(
      () => {
        expect(status).toHaveTextContent(
          "This will take about 13 days. 1,000 likes, 1 existing playlist.",
        );
      },
      { timeout: 1500 },
    );
  });

  test("the focus is kept above the estimate, however high that is", async () => {
    let measure: () => void = () => undefined;
    const observer = { observe: () => undefined, disconnect: vi.fn() };
    vi.stubGlobal("ResizeObserver", function (callback: () => void) {
      measure = callback;
      return observer;
    });
    server();
    const { user } = open("/choose");
    vi.spyOn(await estimate(), "offsetHeight", "get").mockReturnValue(230);
    measure();
    const { style } = document.documentElement;
    expect(style.getPropertyValue("--estimate")).toBe("230px");
    await user.click(screen.getByRole("link", { name: "Segue" }));
    expect(style.getPropertyValue("--estimate")).toBe("");
    expect(observer.disconnect).toHaveBeenCalled();
  });

  test("the estimate stays while a new one is on its way", async () => {
    const { routes } = server();
    const { user } = open("/choose");
    const bar = await estimate();
    await waitFor(() => {
      expect(bar).toHaveTextContent("This will take about 14 days.");
    });
    routes["POST /plan"] = () => new Promise(() => undefined);
    await user.click(await box(/^Liked songs/));
    expect(bar).toHaveTextContent("This will take about 14 days.");
  });

  test("playlists by others are listed, disabled and explained", async () => {
    server();
    open("/choose");
    const bySpotify = await box(/^Discover Weekly/);
    expect(bySpotify).toBeDisabled();
    expect(bySpotify).not.toBeChecked();
    expect(bySpotify).toHaveAccessibleDescription("Made by Spotify, so it can’t be moved.");
    expect(bySpotify).toHaveAccessibleName("Discover Weekly"); // the server does not know its songs
    const byDeniz = await box(/^Deniz’s wedding/);
    expect(byDeniz).toBeDisabled();
    expect(byDeniz).toHaveAccessibleDescription("Made by someone else, so it can’t be moved.");
  });

  test("same-named playlist offers: Add missing songs to it / Make a new playlist", async () => {
    const { lastPlan } = server();
    const { user } = open("/choose");
    await box(/^Road trip/);
    const groups = screen.getAllByRole("group", { name: /playlist with this name/ });
    expect(groups).toHaveLength(1); // only for that one
    expect(groups[0]).toHaveAccessibleName(
      "Road trip: You already have a playlist with this name on YouTube.",
    );
    const group = within(groups[0] as HTMLElement);
    expect(group.getByRole("radio", { name: "Add missing songs to it" })).toBeChecked();
    await user.click(group.getByRole("radio", { name: "Make a new playlist" }));
    await waitFor(() => {
      expect(lastPlan()?.lists[1]).toEqual({ id: 2, mode: "new" });
    });
    await user.click(await box(/^Road trip/));
    expect(screen.queryByRole("radio", { name: "Make a new playlist" })).not.toBeInTheDocument();
  });

  test("a playlist that is no longer on YouTube is made anew", async () => {
    const library: Library = {
      ...aReadLibrary({ ...sunday, selected: true, mode: "append", same_name: false }),
      chosen: true,
    };
    const { lastPlan } = server(library);
    open("/choose");
    await waitFor(() => {
      expect(lastPlan()?.lists).toEqual([{ id: 3, mode: "new" }]);
    });
  });

  /** When it makes sense to ask YouTube again. */
  async function aMinuteLater() {
    await screen.findByRole("button", { name: "Ask again in a minute" });
    act(() => {
      vi.advanceTimersByTime(60_000);
    });
  }

  test("if YouTube could not say what is there, the page says so and asks again", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const unknown = aReadLibrary({ ...roadTrip, same_name: null });
    const { routes, lastPlan } = server(unknown);
    const { user } = open("/choose");
    expect(await screen.findByText(/YouTube didn’t say which playlists/)).toBeVisible();
    await aMinuteLater();
    routes["GET /library"] = { ...unknown, lists: [unknown.lists[0], roadTrip], chosen: true };
    await user.click(screen.getByRole("button", { name: "Ask again" }));
    expect(await screen.findByRole("radio", { name: "Add missing songs to it" })).toBeChecked();
    expect(screen.queryByText(/YouTube didn’t say which playlists/)).not.toBeInTheDocument();
    await waitFor(() => {
      expect(lastPlan()?.lists[1]).toEqual({ id: 2, mode: "append" });
    });
  });

  test.each([
    ["new", "Make a new playlist"],
    ["append", "Add missing songs to it"],
  ] as const)("what was saved stays when YouTube answers later: %s", async (mode, label) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const saved = (same_name: boolean | null): Library => ({
      ...aReadLibrary({ ...roadTrip, selected: true, mode, same_name }),
      chosen: true,
    });
    const { routes, lastPlan } = server(saved(null));
    const { user } = open("/choose");
    await aMinuteLater();
    expect(screen.queryAllByRole("radio")).toHaveLength(mode === "append" ? 2 : 0);
    routes["GET /library"] = saved(true);
    await user.click(screen.getByRole("button", { name: "Ask again" }));
    await waitFor(() => {
      expect(screen.queryByText(/YouTube didn’t say which playlists/)).not.toBeInTheDocument();
    });
    expect(screen.getByRole("radio", { name: label })).toBeChecked();
    await user.click(await box(/^Liked songs/));
    await waitFor(() => {
      expect(lastPlan()?.lists).toEqual([
        { id: 1, mode: "new" },
        { id: 2, mode },
      ]);
    });
  });

  test("asking again is offered once the server asks YouTube again, after a minute", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { asked } = server(aReadLibrary({ ...roadTrip, same_name: null }));
    const { user } = open("/choose");
    const requests = () => asked.filter((one) => one.route === "GET /library").length;
    const early = await screen.findByRole("button", { name: "Ask again in a minute" });
    expect(early).toHaveAttribute("aria-disabled", "true");
    await user.click(early);
    expect(requests()).toBe(1);
    act(() => {
      vi.advanceTimersByTime(60_000);
    });
    await user.click(await screen.findByRole("button", { name: "Ask again" }));
    expect(requests()).toBe(2);
    // YouTube has not answered this time either.
    const again = await screen.findByRole("button", { name: "Ask again in a minute" });
    expect(again).toHaveFocus();
  });

  test("asking again does not help while Segue has no access to Google", async () => {
    server(aReadLibrary({ ...roadTrip, same_name: null }), {
      "GET /connections": [spotify, { ...google, status: "expired" }],
    });
    open("/choose");
    expect(await screen.findByRole("link", { name: "Sign in to Google again" })).toHaveAttribute(
      "href",
      "/setup",
    );
    expect(screen.queryByRole("button", { name: "Ask again" })).not.toBeInTheDocument();
  });

  test("a list above 5,000 songs shows the size warning", async () => {
    const big = aPlaylist(2, "Everything", { songs: 5001 });
    server(aReadLibrary(big, aPlaylist(3, "Nearly everything", { songs: 5000 })));
    open("/choose");
    expect(await box(/^Everything/)).toHaveAccessibleDescription(
      "YouTube Music may only show the newest 5,000 songs in a list.",
    );
    expect(await box(/^Nearly everything/)).not.toHaveAccessibleDescription();
  });

  test("an empty playlist can be ticked, and says what comes of it", async () => {
    server(aReadLibrary(aPlaylist(2, "New playlist", { songs: 0 })));
    open("/choose");
    const empty = await box(/^New playlist 0 songs/);
    expect(empty).toBeChecked();
    expect(empty).toHaveAccessibleDescription("Empty, so Segue won’t create it.");
  });

  test("with nothing ticked the page says what is missing", async () => {
    const { lastPlan } = server(aReadLibrary());
    const { user } = open("/choose");
    await user.click(await box(/^Liked songs/));
    const bar = await estimate();
    expect(bar).toHaveTextContent("Choose at least one list.");
    expect(within(bar).getByRole("button", { name: "Test with 5 songs" })).toBeDisabled();
    await waitFor(() => {
      expect(lastPlan()?.lists).toEqual([]);
    });
    await user.click(await box(/^Liked songs/));
    expect(bar).not.toHaveTextContent("already done");
    await waitFor(() => {
      expect(bar).toHaveTextContent("This will take about 12 days.");
    });
  });

  test("lists without a single song cannot be tested", async () => {
    server(aLibrary({ lists: [{ ...likes, songs: 0 }] }));
    open("/choose");
    const bar = await estimate();
    expect(bar).toHaveTextContent("There are no songs in what you ticked.");
    expect(within(bar).getByRole("button", { name: "Test with 5 songs" })).toBeDisabled();
  });
});

describe("the rest of the page", () => {
  test("albums and podcasts are explained, with their counts", async () => {
    const item = { detail: "", url: null, done: false };
    server(everything, {
      "GET /by-hand": [
        { ...item, id: 1, kind: "album", name: "One" },
        { ...item, id: 2, kind: "album", name: "Two" },
        { ...item, id: 3, kind: "podcast", name: "Three" },
      ],
    });
    open("/choose");
    expect(
      await screen.findByText(
        "YouTube doesn’t let apps save albums or podcasts. You’ll get a list with links so you can add them yourself. It has 2 albums and 1 podcast.",
      ),
    ).toBeVisible();
  });

  test("country is preselected from the browser language and can be changed", async () => {
    browserSpeaks("en", "tr-TR");
    const { lastPlan } = server();
    const { user } = open("/choose");
    const country = await screen.findByLabelText("Country of your YouTube account");
    expect(country).toHaveValue("TR");
    expect(country).toHaveDisplayValue("Türkiye");
    expect(country).toHaveAccessibleDescription("Segue skips videos that can’t be played there.");
    await user.selectOptions(country, "Germany");
    await waitFor(() => {
      expect(lastPlan()?.country).toBe("DE");
    });
  });

  test("without a region in the browser language no country is claimed", async () => {
    const { lastPlan } = server();
    open("/choose");
    expect(await screen.findByLabelText("Country of your YouTube account")).toHaveValue("");
    await waitFor(() => {
      expect(lastPlan()?.country).toBeNull();
    });
  });

  test("download buttons for JSON and CSV appear once the library is read", async () => {
    server();
    open("/choose");
    expect(
      await screen.findByRole("link", { name: "Download your library as JSON" }),
    ).toHaveAttribute("href", "/api/library/export?format=json");
    expect(screen.getByRole("link", { name: /as CSV$/ })).toHaveAttribute(
      "href",
      "/api/library/export?format=csv",
    );
    expect(screen.getByText(/Keep a copy before you cancel Spotify\./)).toBeVisible();
  });

  test("playlists can go first, in the order they are ticked", async () => {
    const { lastPlan } = server();
    const { user } = open("/choose");
    const part = within(await screen.findByRole("group", { name: "Which songs go first?" }));
    expect(part.getByRole("radio", { name: "Your likes, oldest first" })).toBeChecked();
    expect(part.queryByRole("checkbox")).not.toBeInTheDocument();
    await user.click(part.getByRole("radio", { name: "Playlists, in the order you tick them" }));
    await user.click(part.getByRole("checkbox", { name: "Sunday morning" }));
    await user.click(part.getByRole("checkbox", { name: "Road trip" }));
    expect(part.getByRole("checkbox", { name: "Sunday morning 1st" })).toBeChecked();
    expect(part.getByRole("checkbox", { name: "Road trip 2nd" })).toBeChecked();
    await waitFor(() => {
      expect(lastPlan()?.first).toEqual([3, 2]);
    });
    // A list that is no longer moved cannot go first either.
    await user.click(await box(/^Sunday morning 38 songs/));
    expect(part.getByRole("checkbox", { name: "Road trip 1st" })).toBeChecked();
    await waitFor(() => {
      expect(lastPlan()?.first).toEqual([2]);
    });
    await user.click(part.getByRole("radio", { name: "Your likes, oldest first" }));
    await waitFor(() => {
      expect(lastPlan()?.first).toEqual([]);
    });
  });

  test("a single list has no order to choose", async () => {
    server(aReadLibrary());
    open("/choose");
    await box(/^Liked songs/);
    expect(screen.queryByText("Which songs go first?")).not.toBeInTheDocument();
  });
});

describe("going on", () => {
  test("the button leads to the test when the last change is saved", async () => {
    const { routes, plans } = server();
    const { user } = open("/choose");
    await waitFor(() => {
      expect(plans()).toHaveLength(1);
    });
    let answer: (plan: unknown) => void = () => undefined;
    routes["POST /plan"] = () => new Promise((resolve) => (answer = resolve));
    await user.click(await box(/^Sunday morning/));
    const next = screen.getByRole("button", { name: "Test with 5 songs" });
    await user.click(next);
    await waitFor(() => {
      expect(plans()).toHaveLength(2);
    });
    expect(window.location.pathname).toBe("/choose");
    expect(next).toHaveTextContent("Saving your choice");
    expect(next).toHaveAttribute("aria-disabled", "true");
    expect(next).toHaveFocus();
    expect(screen.getByRole("status")).toHaveTextContent("Saving your choice");
    answer(aPlan());
    await waitFor(() => {
      expect(window.location.pathname).toBe("/test");
    });
    expect(plans()[1]?.lists.map((one) => one.id)).toEqual([1, 2]);
  });

  /** A server that takes 100 ms to save, and describes what is saved. */
  function slowServer(state: MoveState) {
    const names = new Map(everything.lists.map((one) => [one.id, one.name]));
    let saved: PlanRequest = { lists: [{ id: 1, mode: "new" }], first: [], country: null };
    const has = (id: number) => saved.lists.some((one) => one.id === id);
    return server(everything, {
      "GET /migration": aMove({ state, account_name: "Jane Doe" }),
      "GET /library": () => ({
        ...everything,
        lists: everything.lists.map((one) => ({ ...one, selected: has(one.id) })),
        chosen: true,
      }),
      "GET /migration/test": () => ({
        songs: [1],
        places: saved.lists.map(({ id }) => ({
          kind: id === 1 ? "liked" : "playlist",
          name: names.get(id),
          playlist_id: null,
          songs: [1],
        })),
        version: "test-1",
      }),
      "POST /plan": async (request: PlanRequest) => {
        await new Promise((resolve) => setTimeout(resolve, 100));
        saved = request;
        return planner(everything)(request);
      },
    });
  }

  test.each([
    [
      "/test",
      "choosing",
      "Like 1 song on YouTube",
      "Create “Sunday morning” with 1 song on YouTube",
    ],
    ["/start", "ready", "Like 1,000 songs on Jane Doe", "Create 1 playlist on Jane Doe"],
  ] as const)(
    "back to %s right after a change: it never shows the choice before",
    async (address, state, before, after) => {
      slowServer(state);
      const { user } = open(address);
      const consent = () => screen.findByRole("button", { name: / on (YouTube|Jane Doe)$/ });
      expect(await consent()).toHaveTextContent(before);
      await user.click(screen.getByRole("link", { name: "Change what to move" }));
      await user.click(await box(/^Sunday morning/));
      await user.click(await box(/^Liked songs/));
      window.history.back();
      await waitFor(() => {
        expect(window.location.pathname).toBe(address);
      });
      expect(await consent()).toHaveTextContent(after);
    },
  );

  test("back to the choice right after a change: the change is there", async () => {
    slowServer("choosing");
    const { user } = open("/test");
    await user.click(await screen.findByRole("link", { name: "Change what to move" }));
    await user.click(await box(/^Sunday morning/));
    window.history.back();
    await waitFor(() => {
      expect(window.location.pathname).toBe("/test");
    });
    window.history.forward();
    expect(await box(/^Sunday morning/)).toBeChecked();
  });

  test("if saving fails, the message stands in the estimate, the choice stays and nobody goes on", async () => {
    const { routes } = server();
    const { user } = open("/choose");
    const bar = await estimate();
    await waitFor(() => {
      expect(bar).toHaveTextContent("This will take about 14 days.");
    });
    const works = routes["POST /plan"];
    routes["POST /plan"] = refuse(503, "YouTube did not respond.");
    await user.click(await box(/^Sunday morning/));
    expect(await within(bar).findByRole("alert")).toHaveTextContent("YouTube did not respond.");
    expect(await box(/^Sunday morning/)).not.toBeChecked();
    await user.click(screen.getByRole("button", { name: "Test with 5 songs" }));
    await act(() => new Promise((resolve) => setTimeout(resolve, 350)));
    expect(window.location.pathname).toBe("/choose");
    expect(screen.queryByText(/^Saving/)).not.toBeInTheDocument();
    routes["POST /plan"] = works;
    await user.click(screen.getByRole("button", { name: "Test with 5 songs" }));
    await waitFor(() => {
      expect(window.location.pathname).toBe("/test");
    });
  });

  test("after the test has passed it reads Continue and leads to the start", async () => {
    const { plans } = server(everything, {
      "GET /migration": aMove({ state: "ready", test_passed: true, account_name: "Jane Doe" }),
    });
    const { user } = open("/choose");
    await user.click(await screen.findByRole("button", { name: "Continue" }));
    await waitFor(() => {
      expect(window.location.pathname).toBe("/start");
    });
    expect(plans().length).toBeGreaterThan(0);
    // Spotify is read again at the end, not now.
    expect(screen.queryByRole("button", { name: /again/ })).not.toBeInTheDocument();
  });

  test("during the move there is nothing to choose", async () => {
    const { asked } = server(everything, {
      "GET /migration": aMove({ state: "running", test_passed: true }),
    });
    open("/choose");
    await waitFor(() => {
      expect(window.location.pathname).toBe("/");
    });
    expect(asked.map((one) => one.route)).not.toContain("POST /plan");
  });
});

describe("reading the library", () => {
  test("while it is read there is nothing to choose", async () => {
    server({ ...everything, reading: "Reading liked songs: 50 of 1,000" });
    open("/choose");
    expect(await progress("Reading liked songs: 50 of 1,000")).toBeVisible();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
      "Reading your Spotify library",
    );
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Download/ })).not.toBeInTheDocument();
  });

  test("a library of another account has to be read first", async () => {
    const { asked, routes } = server(aLibrary());
    const { user } = open("/choose");
    const read = await screen.findByRole("button", { name: "Read my Spotify library" });
    expect(screen.queryByRole("link", { name: /Download/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    routes["POST /library/read"] = () => {
      routes["GET /library"] = { ...aLibrary(), reading: "Starting to read your Spotify library" };
      return { reading: true };
    };
    await user.click(read);
    expect(await progress("Starting to read your Spotify library")).toBeVisible();
    routes["GET /library"] = everything;
    // The page asks every second how far it is.
    await screen.findByRole("checkbox", { name: /^Liked songs/ }, { timeout: 3000 });
    expect(asked.map((one) => one.route)).toContain("POST /library/read");
    expect(screen.getByRole("heading", { level: 1 })).toHaveFocus();
  });

  test("a problem is shown with a way to read again, and the saved copy stays", async () => {
    server({ ...everything, problem: "Spotify is busy right now." });
    open("/choose");
    expect(await screen.findByRole("alert")).toHaveTextContent("Spotify is busy right now.");
    expect(screen.getAllByRole("button", { name: "Read my Spotify library again" })).toHaveLength(
      1,
    );
    expect(await box(/^Liked songs/)).toBeVisible();
  });

  test("reading again keeps the choice, and new playlists get the usual one", async () => {
    const { routes, lastPlan, plans } = server();
    const { user } = open("/choose");
    await user.click(await box(/^Liked songs/));
    routes["POST /library/read"] = () => {
      expect(lastPlan()?.lists.map((one) => one.id)).toEqual([2, 3]); // saved before it is read
      const chosen: Library = {
        ...aReadLibrary(
          { ...roadTrip, selected: true, mode: "append" },
          { ...sunday, selected: true },
          // What the server does with a list it sees for the first time.
          aPlaylist(6, "Workout", { selected: true, mode: "new", same_name: true }),
        ),
        chosen: true,
      };
      routes["GET /library"] = chosen;
      routes["POST /plan"] = planner(chosen);
      plans().length = 0;
      return { reading: true };
    };
    await user.click(screen.getByRole("button", { name: "Read my Spotify library again" }));
    expect(await box(/^Workout/)).toBeChecked();
    expect(await box(/^Liked songs/)).not.toBeChecked();
    await waitFor(() => {
      expect(lastPlan()?.lists).toEqual([
        { id: 2, mode: "append" },
        { id: 3, mode: "new" },
        { id: 6, mode: "append" },
      ]);
    });
  });

  test("while YouTube is asked for the playlists the page says so", async () => {
    server(everything, { "GET /library": () => new Promise(() => undefined) });
    open("/choose");
    expect(await screen.findByText("Reading your YouTube playlists.")).toBeVisible();
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Choose what to move");
  });

  test("without an answer the page says why", async () => {
    server(everything, { "GET /library": refuse(500, "Something went wrong inside Segue.") });
    open("/choose");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Something went wrong inside Segue.",
    );
  });

  test("a start in another tab ends the page", async () => {
    const { routes } = server(everything, {
      "GET /migration": aMove({ state: "ready", test_passed: true }),
    });
    open("/choose");
    await box(/^Liked songs/);
    routes["GET /migration"] = aMove({ state: "running", test_passed: true });
    act(() => {
      FakeEventSource.send({ type: "state", state: "running", reason: null });
    });
    await waitFor(() => {
      expect(window.location.pathname).toBe("/");
    });
  });
});
