// The server for tests: answers by "METHOD /path", and remembers what was asked.

import { vi } from "vitest";
import type { Connection, Library, Move, MoveEvent, Shelf } from "../api/client";

/** What the server answers with 200, a `Response`, or a function that gives one of these. */
type Routes = Record<string, unknown>;

export interface Asked {
  route: string;
  body: unknown;
}

/** What the server sends when it refuses something. */
export function refuse(status: number, detail: string): Response {
  return Response.json({ detail }, { status });
}

/** Changing `routes` later changes what the server answers from then on. */
export function fakeApi(routes: Routes): { routes: Routes; asked: Asked[] } {
  const asked: Asked[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string, init: RequestInit = {}) => {
      const route = `${init.method ?? "GET"} ${path.replace("/api", "")}`;
      const body: unknown = typeof init.body === "string" ? JSON.parse(init.body) : undefined;
      asked.push({ route, body });
      if (!(route in routes)) throw new Error(`The test has no answer for ${route}`);
      const answer = routes[route];
      const result = await (typeof answer === "function"
        ? (answer as (body: unknown) => unknown)(body)
        : answer);
      return result instanceof Response ? result.clone() : Response.json(result);
    }),
  );
  return { routes, asked };
}

/** The event stream. `FakeEventSource.send(event)` is what the server does. */
export class FakeEventSource {
  static opened: FakeEventSource[] = [];
  onmessage: ((message: { data: string }) => void) | null = null;
  isClosed = false;

  constructor(readonly url: string) {
    FakeEventSource.opened.push(this);
  }

  close() {
    this.isClosed = true;
  }

  static send(event: MoveEvent) {
    for (const source of FakeEventSource.opened) {
      if (!source.isClosed) source.onmessage?.({ data: JSON.stringify(event) });
    }
  }
}

export const spotify: Connection = {
  service: "spotify",
  account_name: "Jane Doe",
  status: "connected",
  has_keys: true,
};
export const google: Connection = {
  service: "youtube",
  account_name: "Jane’s music",
  status: "connected",
  has_keys: true,
};
/** Before the first sign-in. */
export const noSpotify: Connection = {
  service: "spotify",
  account_name: null,
  status: null,
  has_keys: false,
};
export const noGoogle: Connection = { ...noSpotify, service: "youtube" };

export function aMove(changes: Partial<Move> = {}): Move {
  return {
    state: "choosing",
    pause_reason: null,
    waiting_for: null,
    account_name: null,
    test_passed: false,
    report: null,
    cleaned_up: false,
    restart_needed: false,
    ...changes,
  };
}

export function aLibrary(changes: Partial<Library> = {}): Library {
  return {
    lists: [],
    first: [],
    country: null,
    chosen: false,
    reading: null,
    problem: null,
    ...changes,
  };
}

/** A library with 1,000 likes. */
export function aReadLibrary(): Library {
  return aLibrary({
    lists: [
      {
        id: 1,
        kind: "liked",
        name: "Liked Songs",
        songs: 1000,
        movable: "yes",
        selected: false,
        mode: "new",
        same_name: false,
      },
    ],
  });
}

type Song = Shelf["boards"][number]["songs"][number];

/** A shelf with one board for each of these lists of statuses. IDs count from 1. */
export function aShelf(...boards: Song["status"][][]): Shelf {
  let id = 0;
  const songs = boards.map((statuses) =>
    statuses.map((status): Song => {
      id += 1;
      return {
        id,
        title: `Tune ${id}`,
        artist: "Paper Lanterns",
        duration_s: 210,
        status,
        reason: null,
      };
    }),
  );
  return {
    moved: boards.flat().filter((status) => status === "moved").length,
    total: id,
    finishes_at: "2026-12-26T08:00:00Z",
    limited_by: "searches",
    boards: songs.map((one, day) => ({
      starts_at: `2026-12-${24 + day}T08:00:00Z`,
      kind: day === 0 ? "today" : "planned",
      songs: one,
    })),
  };
}
