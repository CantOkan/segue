import { type QueryClient, type QueryKey, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import type { MoveEvent, Shelf } from "./client";
import { queries } from "./queries";

/** Keeps what the page shows up to date while the move goes on. Used once, in `App`.
 *
 * The browser connects again by itself. Every connection begins with a "state" event, so what was
 * missed in between is asked for then. */
export function useEvents(): void {
  const client = useQueryClient();
  useEffect(() => {
    const source = new EventSource("/api/migration/events");
    source.onmessage = ({ data }: MessageEvent<string>) => {
      apply(client, JSON.parse(data) as MoveEvent);
    };
    return () => {
      source.close();
    };
  }, [client]);
}

function apply(client: QueryClient, event: MoveEvent): void {
  if (event.type === "state") {
    for (const { queryKey } of [queries.move, queries.shelf, queries.connections]) {
      void askAgain(client, queryKey);
    }
  } else if (event.type === "song") {
    client.setQueryData(queries.shelf.queryKey, (shelf) =>
      shelf === undefined ? undefined : withStatus(shelf, event.id, event.status),
    );
    if (client.isFetching(queries.shelf) > 0) void askAgain(client, queries.shelf.queryKey);
  }
}

/** An answer that is on its way can be older than the event, so it is given up first:
 * `invalidateQueries` alone waits for it if it is the first one. */
async function askAgain(client: QueryClient, queryKey: QueryKey): Promise<void> {
  await client.cancelQueries({ queryKey });
  await client.invalidateQueries({ queryKey });
}

type Status = Shelf["boards"][number]["songs"][number]["status"];

/** The same shelf with one song changed. Everything else stays the same object, so that only
 * this song is drawn again. */
function withStatus(shelf: Shelf, id: number, status: Status): Shelf {
  const board = shelf.boards.find((one) => one.songs.some((song) => song.id === id));
  const before = board?.songs.find((song) => song.id === id);
  if (board === undefined || before === undefined || before.status === status) return shelf;
  const songs = board.songs.map((song) =>
    song === before ? { ...song, status, reason: null } : song,
  );
  return {
    ...shelf,
    moved: shelf.moved + Number(status === "moved") - Number(before.status === "moved"),
    boards: shelf.boards.map((one) => (one === board ? { ...board, songs } : one)),
  };
}
