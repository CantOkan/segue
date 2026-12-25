// The server for tests: answers by "METHOD /path", and remembers what was asked.

import { vi } from "vitest";
import type {
  ByHandItem,
  Connection,
  Consent,
  DailyLimits,
  FailedSong,
  Library,
  Move,
  MoveEvent,
  Plan,
  PlanRequest,
  Report,
  ReviewSong,
  Shelf,
  SongTest,
  VideoChoice,
} from "../api/client";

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
    latest: { moving: null, moved: null },
    account_name: null,
    test_passed: false,
    report: null,
    finished_at: null,
    cleaned_up: false,
    restart_needed: false,
    ...changes,
  };
}

/** Of a final check that has found all three songs. */
export function aReport(changes: Partial<Report> = {}): Report {
  return {
    songs_moved: 3,
    songs_total: 3,
    songs_skipped: 0,
    new_from_spotify: 0,
    new_by_hand: 0,
    read_in_part: [],
    spotify_checked: true,
    spotify_read_at: "2027-01-02T12:03:00Z",
    spotify_not_read_at: null,
    lists_checked_by_user: 0,
    youtube_checked: true,
    missing: 0,
    repeats_refused: 0,
    access_revoked: null,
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

type List = Library["lists"][number];

export const likes: List = {
  id: 1,
  kind: "liked",
  name: "Liked Songs",
  songs: 1000,
  movable: "yes",
  selected: false,
  mode: "new",
  same_name: false,
  added_later: false,
};

export function aPlaylist(id: number, name: string, changes: Partial<List> = {}): List {
  return { ...likes, id, kind: "playlist", name, songs: 40, ...changes };
}

/** A library with 1,000 likes, and these playlists. */
export function aReadLibrary(...playlists: List[]): Library {
  return aLibrary({ lists: [likes, ...playlists] });
}

export const limits: DailyLimits = {
  searches_per_day: 100,
  writes_per_day: 196,
  songs_per_day: 84,
  searches_left: 100,
  writes_left: 196,
  next_reset: "2026-12-25T08:05:00Z",
  list_size: 5000,
};

export function aPlan(changes: Partial<Plan> = {}): Plan {
  return {
    days: 12,
    finishes_at: "2027-01-04T08:05:00Z",
    limited_by: "searches",
    songs: 1000,
    likes: 1000,
    new_playlists: 0,
    existing_playlists: 0,
    test_songs: 5,
    version: "plan-1",
    ...changes,
  };
}

/** Plans the way the server does, as if no song were in two lists. */
export function planner({ lists }: Library): (request: PlanRequest) => Plan {
  return (request) => {
    const chosen = request.lists.map(({ id, mode }) => {
      const list = lists.find((one) => one.id === id);
      if (list === undefined) throw new Error(`There is no list ${id}`);
      return { ...list, mode };
    });
    const songs = chosen.reduce((sum, one) => sum + one.songs, 0);
    const playlists = chosen.filter((one) => one.kind === "playlist" && one.songs > 0);
    return aPlan({
      days: Math.ceil(songs / 84),
      songs,
      likes: chosen.find((one) => one.kind === "liked")?.songs ?? 0,
      new_playlists: playlists.filter((one) => one.mode === "new").length,
      existing_playlists: playlists.filter((one) => one.mode === "append").length,
    });
  };
}

/** The first songs of `aShelf`, all of them likes, unless other places are given. */
export function aSongTest(songs: number, places?: SongTest["places"]): SongTest {
  const ids = Array.from({ length: songs }, (_, index) => index + 1);
  const liked = { kind: "liked" as const, name: "Liked Songs", playlist_id: null, songs: ids };
  return { songs: ids, places: places ?? (songs > 0 ? [liked] : []), version: "test-1" };
}

/** The server when what it is to start is not what the page has described. */
export const CHANGED = "What will be moved has changed. Read it again, then decide.";

/** Starts only what has this version. */
export function onlyWith(version: string, move: Move): (consent: Consent) => unknown {
  return (consent) => (consent.version === version ? move : refuse(409, CHANGED));
}

export function aVideo(id: string, changes: Partial<VideoChoice> = {}): VideoChoice {
  return {
    video_id: id,
    title: `Video ${id}`,
    channel: "Paper Lanterns - Topic",
    duration_s: 210,
    score: 0.7,
    ...changes,
  };
}

/** A song of `aShelf` that needs a choice. */
export function aReviewSong(id: number, changes: Partial<ReviewSong> = {}): ReviewSong {
  return {
    track_id: id,
    title: `Tune ${id}`,
    artists: ["Paper Lanterns"],
    duration_s: 210,
    liked: true,
    candidates: [aVideo(`${id}a`), aVideo(`${id}b`)],
    ...changes,
  };
}

const REASONS = {
  busy: "YouTube did not respond.",
  video_removed: "Removed from YouTube.",
  rating_disabled: "The uploader has turned likes off.",
};

export function aFailedSong(
  id: number,
  kind: keyof typeof REASONS,
  changes: Partial<FailedSong> = {},
): FailedSong {
  return {
    track_id: id,
    title: `Tune ${id}`,
    artists: ["Paper Lanterns"],
    duration_s: 210,
    reasons: [{ kind, text: REASONS[kind] }],
    candidates: [aVideo(`${id}a`)],
    ...changes,
  };
}

let lastItem = 0;
export function anItem(
  kind: ByHandItem["kind"],
  name: string,
  changes: Partial<ByHandItem> = {},
): ByHandItem {
  lastItem += 1;
  return {
    id: lastItem,
    kind,
    name,
    cause: null,
    tick_settles: false,
    detail: "",
    url: null,
    done: false,
    ...changes,
  };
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
  const startOf = (day: number) => `2026-12-${24 + day}T08:00:00Z`;
  const next = songs[1] ?? [];
  return {
    moved: boards.flat().filter((status) => status === "moved").length,
    total: id,
    next: next.length === 0 ? null : { starts_at: startOf(1), songs: next.length },
    finishes_at: "2026-12-26T08:00:00Z",
    limited_by: "searches",
    boards: songs.map((one, day) => ({
      starts_at: startOf(day),
      kind: day === 0 ? "today" : "planned",
      songs: one,
    })),
  };
}
