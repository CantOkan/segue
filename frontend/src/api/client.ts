// Everything the interface asks the server.

import { startsAgain } from "../copy/limits";
import type { components } from "./types";

type Shapes = components["schemas"];
export type Connection = Shapes["ConnectionInfo"];
export type Service = Connection["service"];
export type Keys = Shapes["SignInStart"];
export type Board = Shapes["Board"];
export type ByHandItem = Shapes["ByHandEntry"];
export type Consent = Shapes["Consent"];
export type DailyLimits = Shapes["DailyLimits"];
export type Decision = Shapes["UseCandidate"] | Shapes["UseLink"] | Shapes["SkipSong"];
export type FailedSong = Shapes["FailedSong"];
export type Library = Shapes["LibraryInfo"];
export type Move = Shapes["MoveInfo"];
export type MoveState = Move["state"];
export type MoveEvent =
  | Shapes["StateEvent"]
  | Shapes["SongEvent"]
  | Shapes["AllowanceEvent"]
  | Shapes["LatestEvent"];
export type SongAt = Shapes["SongAt"];
export type Plan = Shapes["Plan"];
export type PlanRequest = Shapes["PlanRequest"];
export type Report = Shapes["FinalReport"];
export type ReviewSong = Shapes["ReviewSong"];
export type Shelf = Shapes["Shelf"];
export type ShelfSong = Shapes["ShelfSong"];
export type SongTest = Shapes["SongTest"];
export type VideoChoice = Shapes["VideoChoice"];

const NOT_RUNNING = "Segue isn’t running. Start it again, then reload this page.";
const TOO_LONG = "Segue didn’t answer for a minute. Reload the page and try again.";
const UNREADABLE = "Segue gave an answer this page can’t read. Reload the page and try again.";

/** Milliseconds. For a pasted link, Segue asks YouTube, and that alone can take 30 seconds. */
const LONGEST_WAIT = 60_000;

/** Something did not work. The message is meant for the user and is shown as it is. */
export class ApiError extends Error {
  constructor(
    message: string,
    /** Whether the server said so, and not that there was no server to ask. */
    readonly isAnswer: boolean,
  ) {
    super(message);
  }
}

async function request<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
  const limit = AbortSignal.timeout(LONGEST_WAIT);
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      signal: limit,
      ...(body !== undefined && {
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    });
  } catch {
    throw new ApiError(limit.aborted ? TOO_LONG : NOT_RUNNING, false);
  }
  const answer: unknown = await response.json().catch(() => undefined);
  if (answer === undefined && limit.aborted) throw new ApiError(TOO_LONG, false);
  if (!response.ok) throw new ApiError(detail(answer) ?? UNREADABLE, true);
  if (answer === undefined) throw new ApiError(UNREADABLE, true);
  return answer as T; // the shapes in types.ts come from the server itself
}

function detail(answer: unknown): string | undefined {
  if (typeof answer !== "object" || answer === null || !("detail" in answer)) return undefined;
  if (typeof answer.detail !== "string") return undefined;
  const { detail, starts_again_at: next } = answer as Shapes["Problem"];
  return next ? `${detail} ${startsAgain(new Date(next))}` : detail;
}

export const api = {
  connections: () => request<Connection[]>("GET", "/connections"),
  connect: (service: Service, keys: Keys) =>
    request<Shapes["SignInAddress"]>("POST", `/connect/${service}`, keys),
  library: () => request<Library>("GET", "/library"),
  readLibrary: () => request<Shapes["ReadingStarted"]>("POST", "/library/read"),
  byHand: () => request<ByHandItem[]>("GET", "/by-hand"),
  tickOff: (item: number, done: boolean) =>
    request<ByHandItem>("POST", `/by-hand/${item}`, { done }),
  limits: () => request<DailyLimits>("GET", "/limits"),
  /** Saves the choice as well. */
  plan: (choice: PlanRequest) => request<Plan>("POST", "/plan", choice),
  move: () => request<Move>("GET", "/migration"),
  shelf: () => request<Shelf>("GET", "/migration/shelf"),
  songTest: () => request<SongTest>("GET", "/migration/test"),
  startTest: (consent: Consent) => request<Move>("POST", "/migration/test", consent),
  answerTest: (appeared: boolean) => request<Move>("POST", "/migration/test/answer", { appeared }),
  start: (consent: Consent) => request<Move>("POST", "/migration/start", consent),
  /** For a finished move. */
  checkAgain: () => request<Move>("POST", "/migration/start"),
  pause: () => request<Move>("POST", "/migration/pause"),
  resume: () => request<Move>("POST", "/migration/resume"),
  review: () => request<ReviewSong[]>("GET", "/review"),
  skipped: () => request<ReviewSong[]>("GET", "/skipped"),
  decide: (song: number, decision: Decision) =>
    request<Shapes["SongDecided"]>("POST", `/review/${song}`, decision),
  failures: () => request<FailedSong[]>("GET", "/failures"),
  /** Without any song: all of them. */
  retry: (songs: number[]) =>
    request<Shapes["RetryResult"]>("POST", "/failures/retry", { track_ids: songs }),
  /** Ends the access to Google and deletes everything that came from YouTube. */
  finish: () => request<Shapes["FinishResult"]>("POST", "/finish"),
};

/** Where the browser downloads the library from. */
export const exportAddress = (format: "json" | "csv") => `/api/library/export?format=${format}`;

/** The address that a person's own app at Spotify or Google has to send them back to. */
export function redirectAddress(service: Service): string {
  // The development server only passes requests on. The app itself is always on this port there.
  const app = import.meta.env.DEV ? "http://127.0.0.1:8321" : window.location.origin;
  return `${app}/api/connect/${service}/callback`;
}
