import { act, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import type { FailedSong, Move, MoveEvent, ReviewSong } from "../api/client";
import {
  FakeEventSource,
  aFailedSong,
  aMove,
  aReviewSong,
  aShelf,
  aVideo,
  fakeApi,
  refuse,
} from "../test/fakeApi";
import { open } from "../test/open";

const LINK = "https://youtu.be/abcdefghijk";
const NOT_A_LINK = "That isn't a YouTube link.";

/** Forgets a song when it is decided or tried again, as the real one does. */
function server(
  songs: { review?: ReviewSong[]; failed?: FailedSong[]; skipped?: ReviewSong[] },
  move: Partial<Move> = {},
  more: Record<string, unknown> = {},
) {
  const { review = [], failed = [], skipped = [] } = songs;
  const lists = { "GET /review": review, "GET /failures": failed, "GET /skipped": skipped };
  const decided = (id: number) => () => {
    for (const route of Object.keys(lists)) {
      fake.routes[route] = (fake.routes[route] as { track_id: number }[]).filter(
        (song) => song.track_id !== id,
      );
    }
    return { track_id: id, status: "waiting" };
  };
  const all = [...review, ...failed, ...skipped].map((song) => song.track_id);
  const fake = fakeApi({
    "GET /migration": aMove({ state: "running", test_passed: true, ...move }),
    "GET /migration/shelf": aShelf(["moved"]),
    "GET /by-hand": [],
    ...lists,
    ...Object.fromEntries(all.map((id) => [`POST /review/${id}`, decided(id)])),
    "POST /failures/retry": ({ track_ids }: { track_ids: number[] }) => {
      const tried = track_ids.length > 0 ? track_ids : failed.map((song) => song.track_id);
      for (const id of tried) decided(id)();
      return { songs: tried.length, left_out: 0 };
    },
    ...more,
  });
  return fake;
}

const title = () => screen.findByRole("heading", { level: 1 });
const part = async (name: string) => within(await screen.findByRole("region", { name }));
const openSong = (name: string) => screen.findByRole("group", { name });
const button = (name: string) => screen.getByRole("button", { name });
const posted = (asked: { route: string; body: unknown }[]) =>
  asked.filter((one) => one.route.startsWith("POST")).map((one) => [one.route, one.body]);

function send(event: MoveEvent) {
  act(() => {
    FakeEventSource.send(event);
  });
}

describe("choosing a video", () => {
  test("review shows song length next to each candidate's length and a link to listen", async () => {
    const layla = aReviewSong(1, {
      title: "Layla - Acoustic",
      artists: ["Eric Clapton", "Another Guitar"],
      duration_s: 286,
      candidates: [
        aVideo("v1", { title: "Layla (Acoustic Live)", duration_s: 290 }),
        aVideo("v2", { title: "Layla (Unplugged)", channel: "Harbour Records", duration_s: 304 }),
        aVideo("v3", { title: "Layla live", duration_s: null }),
      ],
    });
    server({ review: [layla] });
    open("/needs-you");
    const song = within(await openSong("Layla - Acoustic"));
    expect((await part("To review")).getByText("4:46")).toBeVisible();
    expect(screen.getByText("Eric Clapton, Another Guitar")).toBeVisible();
    const choices = song.getAllByRole("radio");
    expect(choices.map((one) => (one as HTMLInputElement).labels?.[0]?.textContent)).toEqual([
      "Layla (Acoustic Live) Paper Lanterns - Topic 4:50",
      "Layla (Unplugged) Harbour Records 5:04 18 seconds longer",
      "Layla live Paper Lanterns - Topic Length unknown",
      "Paste a YouTube link",
    ]);
    expect(choices.filter((one) => (one as HTMLInputElement).checked)).toEqual([]);
    const listen = song.getAllByRole("link", { name: /Listen/ });
    expect(listen.map((one) => one.getAttribute("href"))).toEqual(
      ["v1", "v2", "v3"].map((id) => `https://www.youtube.com/watch?v=${id}`),
    );
    expect(listen[0]).toHaveAttribute("target", "_blank");
    expect(within(listen[0] as HTMLElement).getByAltText("YouTube")).toBeInTheDocument();
  });

  test("Use this match is disabled until something is chosen", async () => {
    const { asked } = server({ review: [aReviewSong(1)] });
    const { user } = open("/needs-you");
    await openSong("Tune 1");
    expect(button("Use this match")).toBeDisabled();
    await user.click(screen.getByRole("radio", { name: /^Paste/ }));
    expect(button("Use this match")).toBeDisabled(); // there is no link yet
    await user.click(screen.getByRole("radio", { name: /^Video 1b/ }));
    expect(button("Use this match")).toBeEnabled();
    await user.click(button("Use this match"));
    await waitFor(async () => {
      expect(await title()).toHaveTextContent("Nothing needs you right now.");
    });
    expect(posted(asked)).toEqual([["POST /review/1", { video_id: "1b" }]]);
  });

  test("pasted text that isn't a YouTube link shows: That isn't a YouTube link.", async () => {
    const { asked, routes } = server({ review: [aReviewSong(1)] });
    const works = routes["POST /review/1"];
    routes["POST /review/1"] = refuse(422, NOT_A_LINK);
    const { user } = open("/needs-you");
    await openSong("Tune 1");
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: "Paste a YouTube link" }));
    const field = screen.getByRole("textbox", { name: "YouTube link" });
    await user.type(field, "Layla");
    await user.click(button("Use this match"));
    await waitFor(() => {
      expect(field).toHaveAccessibleDescription(new RegExp(`^${NOT_A_LINK}`));
    });
    expect(field).toHaveFocus();
    expect(field).toBeInvalid();
    expect(field).toHaveValue("Layla");

    routes["POST /review/1"] = works;
    await user.clear(field);
    expect(screen.queryByText(NOT_A_LINK)).not.toBeInTheDocument();
    await user.type(field, ` ${LINK} {Enter}`);
    await waitFor(async () => {
      expect(await title()).toHaveTextContent("Nothing needs you right now.");
    });
    expect(posted(asked)).toEqual([
      ["POST /review/1", { link: "Layla" }],
      ["POST /review/1", { link: LINK }],
    ]);
  });

  test("a song without any candidate asks for a link at once", async () => {
    server({ review: [aReviewSong(1, { candidates: [] })] });
    open("/needs-you");
    await openSong("Tune 1");
    expect(screen.getByText("Segue found no video for this song.")).toBeVisible();
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Paste a YouTube link" })).toBeVisible();
    expect(screen.getByRole("link", { name: /^Search on YouTube Music/ })).toHaveAttribute(
      "href",
      "https://music.youtube.com/search?q=Tune%201%20Paper%20Lanterns",
    );
    expect(button("Use this match")).toBeDisabled();
  });

  test("another refusal is shown beside the buttons, and the song stays open", async () => {
    server({ review: [aReviewSong(1)] }, {}, { "POST /review/1": refuse(409, "Not now.") });
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("radio", { name: /^Video 1a/ }));
    await user.click(button("Use this match"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Not now.");
    expect(screen.getByRole("radio", { name: /^Video 1a/ })).toBeChecked();
  });

  test("Skip this song needs no confirmation", async () => {
    const { asked } = server({ review: [aReviewSong(1), aReviewSong(2)] });
    const { user } = open("/needs-you");
    await openSong("Tune 1");
    await user.click(button("Skip this song"));
    await openSong("Tune 2");
    expect(posted(asked)).toEqual([["POST /review/1", { skip: true }]]);
  });
});

describe("one song after the other", () => {
  const five = [1, 2, 3, 4, 5].map((id) => aReviewSong(id));

  test("after approval the next song gets focus", async () => {
    server({ review: five.slice(0, 3) });
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("button", { name: /^Tune 2/ })); // not the first one
    expect(screen.getByRole("heading", { name: "Tune 2" })).toHaveFocus();
    expect(screen.queryByRole("group", { name: "Tune 1" })).not.toBeInTheDocument();
    for (const next of ["Tune 3", "Tune 1"]) {
      await user.click(screen.getAllByRole("radio")[0] as HTMLElement);
      await user.click(button("Use this match"));
      await openSong(next);
      expect(screen.getByRole("heading", { name: next })).toHaveFocus();
      expect(button("Use this match")).toBeDisabled();
    }
    await user.click(screen.getAllByRole("radio")[0] as HTMLElement);
    await user.click(button("Use this match"));
    await waitFor(async () => {
      expect(await title()).toHaveTextContent("Nothing needs you right now.");
    });
    expect(await title()).toHaveFocus();
  });

  test("the first song is open at first, and does not take the focus", async () => {
    server({ review: five });
    open("/needs-you");
    await openSong("Tune 1");
    expect(document.body).toHaveFocus();
    expect(screen.getAllByRole("group")).toHaveLength(1);
    const closed = screen.getAllByRole("button", { name: /^Tune/ });
    expect(closed.map((one) => one.textContent)).toEqual(
      [2, 3, 4, 5].map((id) => `Tune ${id} Paper Lanterns 3:30`),
    );
  });

  test("nothing jumps when an event arrives", async () => {
    const { routes } = server({ review: five.slice(1, 4) });
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("radio", { name: /^Video 2b/ }));
    // The search has found two more, and by their place in the move they come first.
    routes["GET /review"] = [five[0], ...five.slice(1, 4).toReversed(), five[4]];
    send({ type: "song", id: 1, status: "review" });
    await waitFor(async () => {
      expect(await title()).toHaveTextContent("5 songs need your choice");
    });
    const titles = (await part("To review")).getAllByRole("heading", { level: 3 });
    expect(titles.map((one) => one.textContent.slice(0, 6))).toEqual(
      [2, 3, 4, 1, 5].map((id) => `Tune ${id}`),
    );
    expect(screen.getByRole("radio", { name: /^Video 2b/ })).toBeChecked();
    expect(screen.getByRole("radio", { name: /^Video 2b/ })).toHaveFocus();
  });

  test("an answer that was on its way does not bring a decided song back", async () => {
    const { routes } = server({ review: five.slice(0, 2) });
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("radio", { name: /^Video 1a/ }));
    let answer: (songs: ReviewSong[]) => void = () => undefined;
    const answers = [new Promise<ReviewSong[]>((resolve) => (answer = resolve))];
    routes["GET /review"] = () => answers.shift() ?? five.slice(1, 2);
    routes["POST /review/1"] = { track_id: 1, status: "waiting" };
    send({ type: "song", id: 9, status: "moved" });
    await user.click(button("Use this match"));
    await openSong("Tune 2");
    answer(five.slice(0, 2));
    await act(() => new Promise((done) => setTimeout(done, 20)));
    expect(await title()).toHaveTextContent("1 song needs your choice");
  });

  test("a song that was decided on another device gives way to the next", async () => {
    const { routes } = server({ review: five.slice(0, 2) });
    open("/needs-you");
    await openSong("Tune 1");
    routes["GET /review"] = five.slice(1, 2);
    send({ type: "song", id: 1, status: "waiting" });
    await openSong("Tune 2");
  });
});

/** An answer that comes when the test says so. */
function later(routes: Record<string, unknown>, route: string) {
  const answers: (() => void)[] = [];
  const now = routes[route];
  routes[route] = (body: unknown) =>
    new Promise((resolve) => {
      answers.push(() => {
        resolve(typeof now === "function" ? (now as (body: unknown) => unknown)(body) : now);
      });
    });
  return async () => {
    await waitFor(() => {
      expect(answers).toHaveLength(1);
    });
    await act(async () => {
      answers[0]?.();
      await new Promise((done) => setTimeout(done, 20));
    });
  };
}
const heading = (name: string) => screen.getByRole("heading", { name });
const closed = (name: string) => screen.getByRole("button", { name: new RegExp(`^${name}`) });

describe("an answer that comes late", () => {
  const songs = {
    review: [1, 2, 3].map((id) => aReviewSong(id)),
    failed: [aFailedSong(4, "busy")],
  };

  test("does not close the song that the user has opened since then", async () => {
    const { routes } = server(songs);
    const answer = later(routes, "POST /review/1");
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("radio", { name: /^Video 1a/ }));
    await user.click(button("Use this match"));
    await user.click(closed("Tune 3"));
    await user.click(screen.getByRole("radio", { name: /^Video 3b/ }));
    await answer();
    expect(await title()).toHaveTextContent("2 songs need your choice, 1 could not be moved");
    expect(screen.getByRole("radio", { name: /^Video 3b/ })).toBeChecked();
    expect(screen.getByRole("radio", { name: /^Video 3b/ })).toHaveFocus();
  });

  test("opens the next song, but takes the focus from nothing else", async () => {
    const { routes } = server(songs);
    const answer = later(routes, "POST /review/1");
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("radio", { name: /^Video 1a/ }));
    await user.click(button("Use this match"));
    act(() => {
      button("Retry Tune 4").focus();
    });
    await answer();
    await openSong("Tune 2");
    expect(button("Retry Tune 4")).toHaveFocus();
  });

  test("gives the focus to the next song if nothing else has it", async () => {
    const { routes } = server(songs);
    const answer = later(routes, "POST /review/1");
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("radio", { name: /^Video 1a/ }));
    await user.click(button("Use this match"));
    await user.click(document.body);
    expect(document.body).toHaveFocus();
    await answer();
    await openSong("Tune 2");
    expect(heading("Tune 2")).toHaveFocus();
  });

  /** What the server says once it has decided about the first of these songs, and an event about it
   * that is here before the answer. */
  async function eventFirst(routes: Record<string, unknown>, left: ReviewSong[]) {
    routes["GET /review"] = left;
    send({ type: "song", id: 1, status: "waiting" });
    await waitFor(async () => {
      expect(await title()).toHaveTextContent(`${left.length} song`);
    });
  }

  test("opens the song that was next at the click, also if an event was faster", async () => {
    const all = [2, 1, 3, 4].map((id) => aReviewSong(id));
    const { routes } = server({ review: all });
    const answer = later(routes, "POST /review/1");
    const { user } = open("/needs-you#song-1");
    await user.click(await screen.findByRole("radio", { name: /^Video 1a/ }));
    await user.click(button("Use this match"));
    await eventFirst(
      routes,
      all.filter((song) => song.track_id !== 1),
    );
    await openSong("Tune 3"); // not the first one
    await answer();
    expect(screen.getByRole("group", { name: "Tune 3" })).toBeVisible();
    expect(heading("Tune 3")).toHaveFocus();
  });

  test("opens the one after it if that is gone, too", async () => {
    const all = [2, 1, 3, 4].map((id) => aReviewSong(id));
    const { routes } = server({ review: all });
    const answer = later(routes, "POST /review/1");
    const { user } = open("/needs-you#song-1");
    await user.click(await screen.findByRole("radio", { name: /^Video 1a/ }));
    await user.click(button("Use this match"));
    await eventFirst(
      routes,
      all.filter((song) => song.track_id !== 1 && song.track_id !== 3),
    );
    await answer();
    await openSong("Tune 4");
    expect(heading("Tune 4")).toHaveFocus();
  });

  test("the focus finds the next song after a retry, also if an event was faster", async () => {
    const failed = [3, 4, 5].map((id) => aFailedSong(id, "busy"));
    const { routes } = server({ failed });
    const answer = later(routes, "POST /failures/retry");
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("button", { name: "Retry Tune 4" }));
    routes["GET /failures"] = failed.filter((song) => song.track_id !== 4);
    send({ type: "song", id: 4, status: "waiting" });
    await waitFor(async () => {
      expect(await title()).toHaveTextContent("2 songs could not be moved");
    });
    await answer();
    expect(heading("Tune 5")).toHaveFocus();
  });

  test("the same for a retry", async () => {
    const { routes } = server({ ...songs, failed: [4, 5].map((id) => aFailedSong(id, "busy")) });
    const answer = later(routes, "POST /failures/retry");
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("button", { name: "Retry Tune 4" }));
    await user.click(closed("Tune 2"));
    await answer();
    expect(await title()).toHaveTextContent("3 songs need your choice, 1 could not be moved");
    expect(screen.getByRole("group", { name: "Tune 2" })).toBeVisible();
    expect(heading("Tune 2")).toHaveFocus();
  });

  test("while a link is checked the page says so, and the buttons of the song wait", async () => {
    const { routes, asked } = server(songs);
    const answer = later(routes, "POST /review/1");
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("radio", { name: /^Paste/ }));
    const status = within(
      screen.getByRole("group", { name: "Tune 1" }).closest("li") as HTMLElement,
    );
    expect(status.getByRole("status")).toBeEmptyDOMElement(); // it is there before its text
    await user.type(screen.getByRole("textbox"), `${LINK}{Enter}`);
    expect(await screen.findByText("Checking the link…")).toHaveAttribute("role", "status");
    for (const name of ["Use this match", "Skip this song"]) {
      expect(button(name)).toHaveAttribute("aria-disabled", "true");
      await user.click(button(name));
    }
    // It says so, too, if the user has looked at another song meanwhile.
    await user.click(closed("Tune 2"));
    expect(screen.queryByText("Checking the link…")).not.toBeInTheDocument();
    await user.click(closed("Tune 1"));
    expect(screen.getByText("Checking the link…")).toBeVisible();
    expect(screen.getByRole("textbox")).toHaveValue(LINK);
    await answer();
    await openSong("Tune 2");
    expect(heading("Tune 2")).toHaveFocus();
    expect(posted(asked)).toEqual([["POST /review/1", { link: LINK }]]);
  });
});

describe("a refusal", () => {
  const two = { review: [aReviewSong(1), aReviewSong(2)] };
  const DECIDED = "This song doesn't need a decision any more. Reload the page.";

  test("that comes when another song is open stands on the closed row", async () => {
    const { routes } = server(two);
    const works = routes["POST /review/1"];
    routes["POST /review/1"] = refuse(422, NOT_A_LINK);
    const answer = later(routes, "POST /review/1");
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("radio", { name: /^Paste/ }));
    await user.type(screen.getByRole("textbox"), "Layla{Enter}");
    await user.click(closed("Tune 2"));
    await user.click(screen.getByRole("radio", { name: /^Video 2a/ }));
    await answer();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(`Tune 1: ${NOT_A_LINK}`);
    expect(alert.closest("li")).toContainElement(closed("Tune 1"));
    expect(screen.getByRole("radio", { name: /^Video 2a/ })).toHaveFocus();

    // Whoever opens it again finds the link and what is wrong with it.
    await user.click(closed("Tune 1"));
    const field = screen.getByRole("textbox", { name: "YouTube link" });
    expect(field).toHaveValue("Layla");
    expect(field).toHaveAccessibleDescription(new RegExp(`^${NOT_A_LINK}`));
    expect(heading("Tune 1")).toHaveFocus();
    routes["POST /review/1"] = works;
    await user.clear(field);
    await user.type(field, `${LINK}{Enter}`);
    await openSong("Tune 2");
    expect(screen.queryByText(new RegExp(NOT_A_LINK))).not.toBeInTheDocument();
  });

  test("does not take the focus from another row", async () => {
    const { routes } = server(
      { ...two, failed: [aFailedSong(4, "busy")] },
      {},
      { "POST /review/1": refuse(422, NOT_A_LINK) },
    );
    const answer = later(routes, "POST /review/1");
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("radio", { name: /^Paste/ }));
    await user.type(screen.getByRole("textbox"), "Layla{Enter}");
    act(() => {
      button("Retry Tune 4").focus();
    });
    await answer();
    expect(await screen.findByText(NOT_A_LINK)).toBeVisible();
    expect(button("Retry Tune 4")).toHaveFocus();
  });

  test("for a song that was decided in another window stands above the list", async () => {
    const { routes } = server(two);
    routes["POST /review/1"] = () => {
      routes["GET /review"] = two.review.slice(1);
      return refuse(409, DECIDED);
    };
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("radio", { name: /^Video 1a/ }));
    await user.click(button("Use this match"));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("“Tune 1” was already decided in another window.");
    expect(await title()).toHaveTextContent("1 song needs your choice");
    expect(alert.compareDocumentPosition(screen.getByRole("region", { name: "To review" }))).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(screen.queryByText(DECIDED)).not.toBeInTheDocument();
    // It has been read when the user goes on.
    await openSong("Tune 2");
    await user.click(button("Skip this song"));
    await waitFor(() => {
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
  });

  test("after a clean-up in another window is told as it is", async () => {
    const over = "This move is finished and its data was removed.";
    const { routes } = server(two);
    routes["POST /review/1"] = () => {
      routes["GET /review"] = [];
      routes["GET /migration"] = aMove({ state: "finished", cleaned_up: true });
      return refuse(409, over);
    };
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("button", { name: "Skip this song" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(over);
  });

  test("is forgotten when all songs are tried again", async () => {
    const both = [aFailedSong(1, "busy"), aFailedSong(2, "busy")];
    const { routes } = server({ failed: both });
    const works = routes["POST /failures/retry"];
    routes["POST /failures/retry"] = refuse(503, "YouTube is busy right now.");
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("button", { name: "Retry Tune 1" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Tune 1: YouTube is busy");
    routes["POST /failures/retry"] = works;
    await user.click(button("Retry all"));
    await waitFor(async () => {
      expect(await title()).toHaveTextContent("Nothing needs you right now.");
    });
    routes["GET /failures"] = both; // they have failed once more
    send({ type: "song", id: 1, status: "failed" });
    await screen.findByRole("button", { name: "Retry Tune 1" });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  test("of a song to review stays when all failed songs are tried again", async () => {
    const both = [aFailedSong(3, "busy"), aFailedSong(4, "busy")];
    server({ ...two, failed: both }, {}, { "POST /review/1": refuse(422, NOT_A_LINK) });
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("radio", { name: /^Paste/ }));
    await user.type(screen.getByRole("textbox"), "Layla{Enter}");
    expect(await screen.findByText(NOT_A_LINK)).toBeVisible();
    await user.click(button("Retry all"));
    await waitFor(async () => {
      expect(await title()).toHaveTextContent("2 songs need your choice");
    });
    expect(screen.getByText(NOT_A_LINK)).toBeVisible();
    expect(screen.getByRole("textbox", { name: "YouTube link" })).toHaveValue("Layla");
  });

  test("of a song that is not tried again stays, too", async () => {
    const [busy, removed] = [
      [aFailedSong(1, "busy"), aFailedSong(2, "busy")],
      aFailedSong(3, "video_removed"),
    ];
    const { routes } = server({ failed: [...busy, removed] });
    routes["POST /review/3"] = refuse(422, NOT_A_LINK);
    routes["POST /failures/retry"] = () => {
      routes["GET /failures"] = [removed];
      return { songs: 2, left_out: 1 };
    };
    const { user } = open("/needs-you");
    await user.click(
      await screen.findByRole("button", { name: "Choose another match for Tune 3" }),
    );
    await user.click(screen.getByRole("radio", { name: /^Paste/ }));
    await user.type(screen.getByRole("textbox"), "Layla{Enter}");
    expect(await screen.findByText(NOT_A_LINK)).toBeVisible();
    await user.click(button("Retry all"));
    expect(await screen.findByText(/^1 song was left out/)).toBeVisible();
    expect(screen.getByText(NOT_A_LINK)).toBeVisible();
  });

  test("is over when its song leaves the page, and does not come back with it", async () => {
    const { routes } = server(two, {}, { "POST /review/1": refuse(422, NOT_A_LINK) });
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("radio", { name: /^Paste/ }));
    await user.type(screen.getByRole("textbox"), "Layla{Enter}");
    expect(await screen.findByText(NOT_A_LINK)).toBeVisible();
    // It is decided in another window, and then it can't be moved.
    routes["GET /review"] = two.review.slice(1);
    send({ type: "song", id: 1, status: "waiting" });
    await openSong("Tune 2");
    routes["GET /failures"] = [aFailedSong(1, "video_removed")];
    send({ type: "song", id: 1, status: "failed" });
    await user.click(
      await screen.findByRole("button", { name: "Choose another match for Tune 1" }),
    );
    expect(screen.queryByText(new RegExp(NOT_A_LINK))).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument(); // nor what was typed
  });

  test("is over, too, when its song goes from one part of the page to the other at once", async () => {
    const { routes } = server(two, {}, { "POST /review/1": refuse(422, NOT_A_LINK) });
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("radio", { name: /^Paste/ }));
    await user.type(screen.getByRole("textbox"), "Layla{Enter}");
    expect(await screen.findByText(NOT_A_LINK)).toBeVisible();
    await user.click(closed("Tune 2"));
    expect(screen.getByRole("alert")).toHaveTextContent(`Tune 1: ${NOT_A_LINK}`);
    routes["GET /review"] = two.review.slice(1);
    routes["GET /failures"] = [aFailedSong(1, "busy")];
    send({ type: "song", id: 1, status: "failed" });
    await screen.findByRole("button", { name: "Retry Tune 1" });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  test("above the list is over when its song is on the page again", async () => {
    const { routes } = server(two);
    routes["POST /review/1"] = () => {
      routes["GET /review"] = two.review.slice(1);
      return refuse(409, DECIDED);
    };
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("radio", { name: /^Video 1a/ }));
    await user.click(button("Use this match"));
    expect(await screen.findByRole("alert")).toHaveTextContent("already decided");
    routes["GET /failures"] = [aFailedSong(1, "busy")]; // what the other window chose
    send({ type: "song", id: 1, status: "failed" });
    await screen.findByRole("button", { name: "Retry Tune 1" });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  test("is not on the row of a song that has gone to the other part meanwhile", async () => {
    const { routes } = server(two);
    routes["POST /review/1"] = () => {
      routes["GET /review"] = two.review.slice(1);
      routes["GET /failures"] = [aFailedSong(1, "busy")];
      return refuse(409, DECIDED);
    };
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("radio", { name: /^Video 1a/ }));
    await user.click(button("Use this match"));
    await screen.findByRole("button", { name: "Retry Tune 1" });
    // But why the choice did not count is said.
    const alert = await screen.findByRole("alert"); // the only one
    expect(alert).toHaveTextContent("“Tune 1” was already decided in another window.");
    expect(alert.closest("li")).toBeNull();
  });

  test("of a retry stands above the list if the song is gone", async () => {
    const { routes } = server({ failed: [aFailedSong(1, "busy"), aFailedSong(2, "busy")] });
    routes["POST /failures/retry"] = () => {
      routes["GET /failures"] = [aFailedSong(2, "busy")];
      return refuse(503, "YouTube is busy right now. Try again in a little while.");
    };
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("button", { name: "Retry Tune 1" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("“Tune 1” was already decided");
  });
});

describe("the order of the likes", () => {
  const note = "Songs you approve now will appear nearer the top of your likes.";

  test("late approval shows the order note", async () => {
    server({ review: [aReviewSong(1, { liked: false }), aReviewSong(2), aReviewSong(3)] });
    open("/needs-you");
    expect(await screen.findAllByText(note)).toHaveLength(1);
  });

  test("songs that only go to playlists do not change it", async () => {
    server({ review: [aReviewSong(1, { liked: false })] });
    open("/needs-you");
    await openSong("Tune 1");
    expect(screen.queryByText(note)).not.toBeInTheDocument();
  });
});

describe("songs that failed", () => {
  test("failed songs show the reason, and Choose another match only when the video is the problem", async () => {
    server({
      failed: [
        aFailedSong(1, "busy", { artists: ["Ada Merritt", "Niko Papadakis"] }),
        aFailedSong(2, "video_removed"),
        aFailedSong(3, "rating_disabled"),
      ],
    });
    open("/needs-you");
    expect(await title()).toHaveTextContent("3 songs could not be moved");
    const failed = await part("Could not be moved");
    const rows = failed.getAllByRole("listitem").map((row) => [
      row.querySelector("p")?.textContent,
      within(row)
        .getAllByRole("button")
        .map((one) => one.textContent),
    ]);
    expect(rows).toEqual([
      ["YouTube did not respond.", ["Retry Tune 1"]],
      ["Removed from YouTube.", ["Choose another match for Tune 2"]],
      ["The uploader has turned likes off.", ["Choose another match for Tune 3"]],
    ]);
    expect(failed.getByText("Ada Merritt, Niko Papadakis")).toBeVisible();
    expect(screen.queryByRole("region", { name: "To review" })).not.toBeInTheDocument();
  });

  test("a song that failed in two playlists gives both reasons", async () => {
    const reasons: FailedSong["reasons"] = [
      { kind: "playlist_full", text: "The YouTube playlist “Mix” is full." },
      { kind: "playlist_gone", text: "The YouTube playlist “Gym” no longer exists." },
    ];
    server({ failed: [aFailedSong(1, "busy", { reasons })] });
    open("/needs-you");
    for (const { text } of reasons) expect(await screen.findByText(text)).toBeVisible();
  });

  test("Retry tries this song again, and the next one gets the focus", async () => {
    const { asked } = server({ failed: [aFailedSong(1, "busy"), aFailedSong(2, "busy")] });
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("button", { name: "Retry Tune 1" }));
    await waitFor(async () => {
      expect(await title()).toHaveTextContent("1 song could not be moved");
    });
    expect(posted(asked)).toEqual([["POST /failures/retry", { track_ids: [1] }]]);
    expect(screen.getByRole("heading", { name: "Tune 2" })).toHaveFocus();
    await user.click(button("Retry Tune 2"));
    await waitFor(async () => {
      expect(await title()).toHaveFocus();
    });
  });

  test("Retry all sends an empty list", async () => {
    const { asked } = server({ failed: [aFailedSong(1, "busy"), aFailedSong(2, "busy")] });
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("button", { name: "Retry all" }));
    await waitFor(async () => {
      expect(await title()).toHaveTextContent("Nothing needs you right now.");
    });
    expect(posted(asked)).toEqual([["POST /failures/retry", { track_ids: [] }]]);
    expect(await title()).toHaveFocus();
  });

  test.each([
    ["one song", [aFailedSong(1, "busy")]],
    [
      "one song beside others where only another video helps",
      [
        aFailedSong(1, "busy"),
        aFailedSong(2, "rating_disabled"),
        aFailedSong(3, "rating_disabled"),
      ],
    ],
  ])("there is no Retry all for %s", async (_, failed) => {
    server({ failed });
    open("/needs-you");
    expect(await screen.findByRole("button", { name: "Retry Tune 1" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Retry all" })).not.toBeInTheDocument();
  });

  test("Retry all says what it does about videos that were removed", async () => {
    server({ failed: [aFailedSong(1, "video_removed"), aFailedSong(2, "busy")] });
    open("/needs-you");
    expect(await screen.findByRole("button", { name: "Retry all" })).toBeVisible();
    expect(
      screen.getByText("Segue searches again for songs whose video was removed."),
    ).toBeVisible();
  });

  test("Retry all says how many songs were left out because YouTube did not answer", async () => {
    const [removed, busy] = [
      [1, 2].map((id) => aFailedSong(id, "video_removed")),
      aFailedSong(3, "busy"),
    ];
    const { routes } = server({ failed: [...removed, busy] });
    const works = routes["POST /failures/retry"];
    routes["POST /failures/retry"] = () => {
      routes["GET /failures"] = removed;
      return { songs: 1, left_out: 2 };
    };
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("button", { name: "Retry all" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "2 songs were left out because YouTube didn’t answer. Try them again in a few minutes.",
    );
    expect(await title()).toHaveTextContent("2 songs could not be moved");
    routes["POST /failures/retry"] = works;
    await user.click(button("Retry all"));
    await waitFor(async () => {
      expect(await title()).toHaveTextContent("Nothing needs you right now.");
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  test("the only song that was left out", async () => {
    const removed = aFailedSong(1, "video_removed");
    const { routes } = server({ failed: [removed, aFailedSong(2, "busy")] });
    routes["POST /failures/retry"] = () => {
      routes["GET /failures"] = [removed];
      return { songs: 1, left_out: 1 };
    };
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("button", { name: "Retry all" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "1 song was left out because YouTube didn’t answer. Try it again in a few minutes.",
    );
    // With another video it is not left out any more.
    await user.click(button("Choose another match for Tune 1"));
    await user.click(screen.getByRole("radio", { name: /^Video 1a/ }));
    await user.click(button("Use this match"));
    await waitFor(async () => {
      expect(await title()).toHaveTextContent("Nothing needs you right now.");
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  test("why a retry was refused stands next to that song", async () => {
    const busy = "YouTube is busy right now. Try again in a little while.";
    server(
      { failed: [aFailedSong(1, "busy"), aFailedSong(2, "busy")] },
      {},
      { "POST /failures/retry": refuse(503, busy) },
    );
    const { user } = open("/needs-you");
    await user.click(await screen.findByRole("button", { name: "Retry Tune 2" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(busy);
    expect(alert.closest("li")).toHaveTextContent("Tune 2");
  });

  test("without another video it asks for a link", async () => {
    server({ failed: [aFailedSong(1, "video_removed", { candidates: [] })] });
    const { user } = open("/needs-you");
    await user.click(
      await screen.findByRole("button", { name: "Choose another match for Tune 1" }),
    );
    expect(screen.getByText("Segue found no other video for this song.")).toBeVisible();
    expect(screen.getByRole("textbox", { name: "Paste a YouTube link" })).toBeVisible();
  });

  test("Choose another match opens the song in its place", async () => {
    const { asked } = server({
      review: [aReviewSong(1)],
      failed: [aFailedSong(2, "video_removed"), aFailedSong(3, "busy")],
    });
    const { user } = open("/needs-you");
    expect(await title()).toHaveTextContent("1 song needs your choice, 2 could not be moved");
    await user.click(button("Choose another match for Tune 2"));
    await openSong("Tune 2");
    expect(screen.getByRole("heading", { name: "Tune 2" })).toHaveFocus();
    expect(screen.getAllByRole("group")).toHaveLength(1); // the other one is closed
    await user.click(screen.getByRole("radio", { name: /^Video 2a/ }));
    await user.click(button("Use this match"));
    await waitFor(async () => {
      expect(await title()).toHaveTextContent("1 song needs your choice, 1 could not be moved");
    });
    expect(posted(asked)).toEqual([["POST /review/2", { video_id: "2a" }]]);
    expect(screen.getByRole("heading", { name: "Tune 3" })).toHaveFocus();
  });
});

describe("nothing to do", () => {
  test("nothing left shows: Nothing needs you right now.", async () => {
    server({});
    open("/needs-you");
    expect(await title()).toHaveTextContent("Nothing needs you right now.");
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
  });

  test("without the songs the page says why", async () => {
    server({}, {}, { "GET /failures": refuse(500, "Something went wrong inside Segue.") });
    open("/needs-you");
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
  });
});

describe("a link from the shelf", () => {
  const songs = {
    review: [aReviewSong(1), aReviewSong(2)],
    failed: [aFailedSong(3, "busy"), aFailedSong(4, "rating_disabled")],
    skipped: [aReviewSong(5)],
  };

  test("opens that song", async () => {
    const { asked } = server(songs);
    open("/needs-you#song-2");
    await openSong("Tune 2");
    expect(screen.getByRole("heading", { name: "Tune 2" })).toHaveFocus();
    expect(asked.map((one) => one.route)).not.toContain("GET /skipped"); // not needed
  });

  test("the page never goes away again, whatever is decided", async () => {
    const { asked } = server(songs);
    const { user } = open("/needs-you#song-2");
    await openSong("Tune 2");
    const page = await title();
    await user.click(button("Skip this song"));
    await openSong("Tune 1");
    expect(heading("Tune 1")).toHaveFocus();
    await user.click(button("Skip this song"));
    await waitFor(() => {
      expect(page).toHaveTextContent("2 songs could not be moved");
    });
    expect(page).toHaveFocus();
    expect(page).toBeInTheDocument();
    expect(asked.map((one) => one.route)).not.toContain("GET /skipped");
  });

  test("after the last song the focus is on the heading", async () => {
    server({ review: songs.review.slice(0, 1) });
    const { user } = open("/needs-you#song-1");
    await openSong("Tune 1");
    const page = await title();
    await user.click(button("Skip this song"));
    await waitFor(() => {
      expect(page).toHaveTextContent("Nothing needs you right now.");
    });
    expect(page).toHaveFocus();
  });

  test("to another song while the page is open does not empty it", async () => {
    const { routes } = server(songs);
    const answer = later(routes, "GET /skipped");
    open("/needs-you#song-2");
    await openSong("Tune 2");
    const page = await title();
    act(() => {
      window.history.pushState(null, "", "/needs-you#song-5");
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    await openSong("Tune 1");
    expect(page).toBeInTheDocument();
    await answer();
    await openSong("Tune 5");
    expect(heading("Tune 5")).toHaveFocus();
  });

  test("a skipped song stays on the page while the user looks at another one", async () => {
    server(songs);
    const { user } = open("/needs-you#song-5");
    await openSong("Tune 5");
    await user.click(closed("Tune 1"));
    expect((await part("You skipped this song")).getByRole("button")).toHaveTextContent("Tune 5");
  });

  test("leads to a failed song too", async () => {
    server(songs);
    open("/needs-you#song-3");
    expect(await screen.findByRole("heading", { name: "Tune 3" })).toHaveFocus();
  });

  test("a failed song that needs another video is opened", async () => {
    server(songs);
    open("/needs-you#song-4");
    await openSong("Tune 4");
    expect(screen.getByRole("heading", { name: "Tune 4" })).toHaveFocus();
  });

  test("a song that was skipped can be chosen after all", async () => {
    const { asked } = server({ skipped: songs.skipped }, { state: "finished" });
    const { user } = open("/needs-you#song-5");
    await openSong("Tune 5");
    expect(await title()).toHaveTextContent("Nothing needs you right now.");
    expect((await part("You skipped this song")).getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByRole("heading", { name: "Tune 5" })).toHaveFocus();
    expect(screen.queryByRole("button", { name: "Skip this song" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /^Video 5a/ }));
    await user.click(button("Use this match"));
    await waitFor(async () => {
      expect(await title()).toHaveFocus();
    });
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
    expect(posted(asked)).toEqual([["POST /review/5", { video_id: "5a" }]]);
  });

  test.each(["#song-99", "#song-", "#other", ""])(
    "an address that ends in “%s” opens the page normally",
    async (hash) => {
      server(songs);
      open(`/needs-you${hash}`);
      await openSong("Tune 1");
      expect(document.body).toHaveFocus();
      expect(await title()).toHaveTextContent("2 songs need your choice, 2 could not be moved");
    },
  );
});
