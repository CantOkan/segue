import { QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { expect, test } from "vitest";
import { FakeEventSource, aMove, aShelf, fakeApi } from "../test/fakeApi";
import { useEvents } from "./events";
import { newQueryClient, queries } from "./queries";

async function listen() {
  const server = fakeApi({
    "GET /migration": aMove({ state: "running", test_passed: true }),
    "GET /migration/shelf": aShelf(["moved", "waiting"], ["waiting", "waiting"]),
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
  await waitFor(() => {
    expect(hook.result.current.shelf).toBeDefined();
    expect(hook.result.current.move).toBeDefined();
  });
  server.asked.length = 0;
  return { ...server, ...hook, client };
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
  send({ type: "song", id: 1, status: "failed" });
  await waitFor(() => {
    expect(result.current.shelf?.moved).toBe(0);
  });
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

test("the connection closes with the page", async () => {
  const { unmount } = await listen();
  expect(FakeEventSource.opened.map((one) => one.url)).toEqual(["/api/migration/events"]);
  unmount();
  expect(FakeEventSource.opened[0]?.isClosed).toBe(true);
});
