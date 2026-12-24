import { type QueryClient, type QueryKey, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import type { MoveEvent, Shelf } from "./client";
import { SONG_TEST, queries } from "./queries";

/** Keeps what the page shows up to date while the move goes on. Used once, in `App`.
 *
 * The browser connects again by itself. Every connection begins with a "state" event, so what was
 * missed in between is asked for then. */
export function useEvents(): void {
  const client = useQueryClient();
  useEffect(() => {
    const { askAgain, stop } = newAsker(client);
    const source = new EventSource("/api/migration/events");
    source.onmessage = ({ data }: MessageEvent<string>) => {
      apply(client, askAgain, JSON.parse(data) as MoveEvent);
    };
    return () => {
      source.close();
      stop();
    };
  }, [client]);
}

type AskAgain = (queryKey: QueryKey) => void;

function apply(client: QueryClient, askAgain: AskAgain, event: MoveEvent): void {
  if (event.type === "state") {
    for (const { queryKey } of [queries.move, queries.shelf, queries.connections]) {
      askAgain(queryKey);
    }
    askAgain(SONG_TEST);
  } else if (event.type === "song") {
    client.setQueryData(queries.shelf.queryKey, (shelf) =>
      shelf === undefined ? undefined : withStatus(shelf, event.id, event.status),
    );
    if (client.isFetching(queries.shelf) > 0) askAgain(queries.shelf.queryKey);
    askAgain(SONG_TEST); // another song may take its place; costs nothing outside the test
  }
}

/** An answer that is on its way can be older than an event. It may still arrive, so that events
 * that keep coming cannot hold up the page, and then one more question covers them all. */
function newAsker(client: QueryClient): { askAgain: AskAgain; stop: () => void } {
  const waiting = new Set<QueryKey>();
  const askAgain = (queryKey: QueryKey) => {
    if (client.isFetching({ queryKey }) > 0) {
      waiting.add(queryKey);
    } else {
      waiting.delete(queryKey);
      void client.invalidateQueries({ queryKey });
    }
  };
  const stop = client.getQueryCache().subscribe(() => {
    waiting.forEach(askAgain);
  });
  return { askAgain, stop };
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
