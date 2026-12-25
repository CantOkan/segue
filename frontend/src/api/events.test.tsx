import { QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, test } from "vitest";
import { FakeEventSource, aMove, aShelf, fakeApi } from "../test/fakeApi";
import type { Shelf } from "./client";
import { useEvents } from "./events";
import { newQueryClient, queries } from "./queries";

function start(more: Record<string, unknown> = {}) {
  const server = fakeApi({
    "GET /migration": aMove({ state: "running", test_passed: true }),
    "GET /migration/shelf": aShelf(["moved", "waiting"], ["waiting", "waiting"]),
    ...more,
  });
  const client = newQueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const hook = renderHook(
    () => {
      useEvents();
      return { move: useQuery(queries.move).data, shelf: useQuery(queries.shelf).data };
    },
    { wrapper },
  );
  return { ...server, ...hook, client };
}

/** After the first load. */
async function listen() {
  const started = start();
  await waitFor(() => {
    expect(started.result.current.shelf).toBeDefined();
    expect(started.result.current.move).toBeDefined();
  });
  started.asked.length = 0;
  return started;
}

const send = (event: Parameters<typeof FakeEventSource.send>[0]) => {
  act(() => {
    FakeEventSource.send(event);
  });
};

test("a song event changes only that song", async () => {
  const { result, asked } = await listen();
  const before = result.current.shelf;
  send({ type: "song", id: 2, status: "moved" });
  await waitFor(() => {
    expect(result.current.shelf?.boards[0]?.songs[1]?.status).toBe("moved");
  });
  const after = result.current.shelf;
  expect(after?.moved).toBe(2);
  expect(after?.boards[0]?.songs[0]).toBe(before?.boards[0]?.songs[0]);
  expect(after?.boards[1]).toBe(before?.boards[1]);
  expect(asked).toEqual([]);
});

test("a song that is no longer moved is not counted", async () => {
  const { result } = await listen();
  send({ type: "song", id: 1, status: "waiting" });
  await waitFor(() => {
    expect(result.current.shelf?.moved).toBe(0);
  });
});

test.each([
  ["a song that fails, for the reason", 2, "failed"],
  ["a song that goes to review", 2, "review"],
  ["a song of another day, because it is on today’s board from now on", 3, "moved"],
] as const)("the shelf is asked for again after %s", async (_, id, status) => {
  const { result, asked } = await listen();
  send({ type: "song", id, status });
  await waitFor(() => {
    expect(asked.map((one) => one.route)).toEqual(["GET /migration/shelf"]);
  });
  expect(result.current.shelf).toBeDefined(); // it stays while the new one is on its way
});

describe("a song that was planned for a later day", () => {
  /** What the page shows until the shelf has been read again. */
  async function listenTo(shelf: Shelf) {
    const started = start({ "GET /migration/shelf": shelf });
    await waitFor(() => {
      expect(started.result.current.shelf).toBeDefined();
    });
    started.routes["GET /migration/shelf"] = () => new Promise(() => undefined);
    const boards = () =>
      started.result.current.shelf?.boards.map((board) =>
        board.songs.map((song) => `${song.id} ${song.status}`),
      );
    return { ...started, boards };
  }

  test.each(["moved", "review", "failed"] as const)(
    "is at once on today’s board, before those that wait there: %s",
    async (status) => {
      const { boards } = await listenTo(
        aShelf(["moved", "waiting"], ["waiting", "waiting"], ["waiting"]),
      );
      send({ type: "song", id: 3, status });
      await waitFor(() => {
        expect(boards()).toEqual([
          ["1 moved", `3 ${status}`, "2 waiting"],
          ["4 waiting"],
          ["5 waiting"],
        ]);
      });
    },
  );

  test("takes its board along if it was the last one there", async () => {
    const { boards, result } = await listenTo(
      aShelf(["moved", "review"], ["waiting"], ["waiting"]),
    );
    send({ type: "song", id: 3, status: "moved" });
    await waitFor(() => {
      expect(boards()).toEqual([["1 moved", "2 review", "3 moved"], ["4 waiting"]]);
    });
    expect(result.current.shelf?.moved).toBe(2);
  });

  test("stays where it is if it still waits, or if there is no board of today", async () => {
    const shelf = aShelf([], ["skipped", "waiting"]);
    const { boards } = await listenTo({ ...shelf, boards: shelf.boards.slice(1) });
    send({ type: "song", id: 1, status: "waiting" });
    send({ type: "song", id: 2, status: "moved" });
    await waitFor(() => {
      expect(boards()).toEqual([["1 waiting", "2 moved"]]);
    });
  });
});

test("the song that moves now is told by the event, and nothing is asked for", async () => {
  const { result, asked } = await listen();
  const latest = {
    moving: { title: "Tune 2", artist: "Paper Lanterns", at: "2026-12-24T18:00:05Z" },
    moved: { title: "Tune 1", artist: "Paper Lanterns", at: "2026-12-24T18:00:03Z" },
  };
  send({ type: "latest", latest });
  await waitFor(() => {
    expect(result.current.move?.latest).toEqual(latest);
  });
  expect(result.current.move?.state).toBe("running");
  expect(asked).toEqual([]);
});

test("an unknown song and an unknown event change nothing", async () => {
  const { result, asked } = await listen();
  const before = result.current.shelf;
  send({ type: "song", id: 99, status: "moved" });
  send({ type: "allowance" });
  expect(result.current.shelf).toBe(before);
  expect(asked).toEqual([]);
});

test("every new connection begins with the state, which refreshes the move and the shelf once", async () => {
  const { asked } = await listen();
  send({ type: "state", state: "running", reason: null });
  await waitFor(() => {
    expect(asked.map((one) => one.route).sort()).toEqual([
      "GET /migration",
      "GET /migration/shelf",
    ]);
  });
});

test("a shelf that is on its way when a song changes is asked for again", async () => {
  const { result, routes, client } = await listen();
  let answer: (shelf: unknown) => void = () => undefined;
  routes["GET /migration/shelf"] = () => new Promise((resolve) => (answer = resolve));
  void client.invalidateQueries(queries.shelf);
  const old = aShelf(["moved", "waiting"], ["waiting", "waiting"]);
  await waitFor(() => {
    expect(client.isFetching(queries.shelf)).toBe(1);
  });
  routes["GET /migration/shelf"] = aShelf(["moved", "moved"], ["waiting", "waiting"]);
  send({ type: "song", id: 2, status: "moved" });
  answer(old);
  await waitFor(() => {
    expect(client.isFetching()).toBe(0);
  });
  expect(result.current.shelf?.boards[0]?.songs[1]?.status).toBe("moved");
});

test("a song that changes during the first load of the shelf is not missed", async () => {
  let answer: (shelf: unknown) => void = () => undefined;
  const { result, routes, asked } = start({
    "GET /migration/shelf": () => new Promise((resolve) => (answer = resolve)),
  });
  await waitFor(() => {
    expect(asked.map((one) => one.route)).toContain("GET /migration/shelf");
  });
  routes["GET /migration/shelf"] = aShelf(["moved", "moved"], ["waiting", "waiting"]);
  send({ type: "song", id: 2, status: "moved" });
  answer(aShelf(["moved", "waiting"], ["waiting", "waiting"])); // from before the event
  await waitFor(() => {
    expect(result.current.shelf?.boards[0]?.songs[1]?.status).toBe("moved");
  });
});

test("a state that changes during the first load of the move is not missed", async () => {
  let answer: (move: unknown) => void = () => undefined;
  const { result, routes, asked } = start({
    "GET /migration": () => new Promise((resolve) => (answer = resolve)),
  });
  await waitFor(() => {
    expect(asked.map((one) => one.route)).toContain("GET /migration");
  });
  routes["GET /migration"] = aMove({ state: "finished", test_passed: true });
  send({ type: "state", state: "finished", reason: null });
  answer(aMove({ state: "checking", test_passed: true }));
  await waitFor(() => {
    expect(result.current.move?.state).toBe("finished");
  });
});

const SONGS = 20;
const shelfWith = (moved: number) =>
  aShelf(Array.from({ length: SONGS }, (_, index) => (index < moved ? "moved" : "waiting")));

describe("a burst of events during one slow load ends in one more load", () => {
  const slowly = () => {
    const answers: ((shelf: unknown) => void)[] = [];
    return { answers, load: () => new Promise((resolve) => answers.push(resolve)) };
  };

  test.each([
    ["the first load", true],
    ["a later load", false],
  ])("songs during %s", async (_, isFirst) => {
    const { answers, load } = slowly();
    const { result, routes, asked, client } = isFirst
      ? start({ "GET /migration/shelf": load })
      : await listen();
    routes["GET /migration/shelf"] = load;
    if (!isFirst) void client.invalidateQueries(queries.shelf);
    await waitFor(() => {
      expect(answers).toHaveLength(1);
    });
    for (let id = 1; id <= SONGS; id++) {
      send({ type: "song", id, status: "moved" });
      await act(() => new Promise((resolve) => setTimeout(resolve, 1)));
    }
    expect(answers).toHaveLength(1); // the running load may end
    answers[0]?.(shelfWith(3)); // from before most of the events
    await waitFor(() => {
      expect(answers).toHaveLength(2);
    });
    expect(result.current.shelf?.moved).toBe(3);
    answers[1]?.(shelfWith(SONGS));
    await waitFor(() => {
      expect(result.current.shelf?.moved).toBe(SONGS);
    });
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(asked.filter((one) => one.route === "GET /migration/shelf")).toHaveLength(2);
  });

  test("states during the first load", async () => {
    const { answers, load } = slowly();
    const { result, asked } = start({ "GET /migration": load });
    for (let count = 1; count <= 20; count++) {
      send({ type: "state", state: count % 2 ? "checking" : "running", reason: null });
      await act(() => new Promise((resolve) => setTimeout(resolve, 1)));
    }
    answers[0]?.(aMove({ state: "checking", test_passed: true }));
    await waitFor(() => {
      expect(answers).toHaveLength(2);
    });
    answers[1]?.(aMove({ state: "finished", test_passed: true }));
    await waitFor(() => {
      expect(result.current.move?.state).toBe("finished");
    });
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(asked.filter((one) => one.route === "GET /migration")).toHaveLength(2);
  });
});

test("the connection closes with the page", async () => {
  const { unmount } = await listen();
  expect(FakeEventSource.opened.map((one) => one.url)).toEqual(["/api/migration/events"]);
  unmount();
  expect(FakeEventSource.opened[0]?.isClosed).toBe(true);
});
