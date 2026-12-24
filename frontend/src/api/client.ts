// Everything the interface asks the server.

import type { components } from "./types";

type Shapes = components["schemas"];
export type Connection = Shapes["ConnectionInfo"];
export type Service = Connection["service"];
export type Keys = Shapes["SignInStart"];
export type DailyLimits = Shapes["DailyLimits"];
export type Library = Shapes["LibraryInfo"];
export type Move = Shapes["MoveInfo"];
export type MoveState = Move["state"];
export type MoveEvent = Shapes["StateEvent"] | Shapes["SongEvent"] | Shapes["AllowanceEvent"];
export type Plan = Shapes["Plan"];
export type Shelf = Shapes["Shelf"];

const NOT_RUNNING = "Segue isn’t running. Start it again, then reload this page.";
const UNREADABLE = "Segue gave an answer this page can’t read. Reload the page and try again.";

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
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      ...(body !== undefined && {
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    });
  } catch {
    throw new ApiError(NOT_RUNNING, false);
  }
  const answer: unknown = await response.json().catch(() => undefined);
  if (!response.ok) throw new ApiError(detail(answer) ?? UNREADABLE, true);
  if (answer === undefined) throw new ApiError(UNREADABLE, true);
  return answer as T; // the shapes in types.ts come from the server itself
}

function detail(answer: unknown): string | undefined {
  const isRefusal = typeof answer === "object" && answer !== null && "detail" in answer;
  return isRefusal && typeof answer.detail === "string" ? answer.detail : undefined;
}

export const api = {
  connections: () => request<Connection[]>("GET", "/connections"),
  connect: (service: Service, keys: Keys) =>
    request<Shapes["SignInAddress"]>("POST", `/connect/${service}`, keys),
  library: () => request<Library>("GET", "/library"),
  readLibrary: () => request<Shapes["ReadingStarted"]>("POST", "/library/read"),
  move: () => request<Move>("GET", "/migration"),
  shelf: () => request<Shelf>("GET", "/migration/shelf"),
};

/** The address that a person's own app at Spotify or Google has to send them back to. */
export function redirectAddress(service: Service): string {
  // The development server only passes requests on. The app itself is always on this port there.
  const app = import.meta.env.DEV ? "http://127.0.0.1:8321" : window.location.origin;
  return `${app}/api/connect/${service}/callback`;
}
