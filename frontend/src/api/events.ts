import { type QueryClient, type QueryKey, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { rememberArrival } from "./arrivals";
import type { Board, MoveEvent, Shelf, ShelfSong } from "./client";
import { SONG_TEST, queries } from "./queries";

/** What every song can change: those that need the user, and what is left of the day. */
const WITH_EACH_SONG = [queries.review, queries.failures, queries.limits];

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
    for (const { queryKey } of [
      queries.move,
      queries.shelf,
      queries.connections,
      queries.byHand,
      ...WITH_EACH_SONG,
    ]) {
      askAgain(queryKey);
    }
    askAgain(SONG_TEST);
  } else if (event.type === "song") {
    if (event.status === "moved") rememberArrival(client, event.id);
    const before = client.getQueryData(queries.shelf.queryKey);
    client.setQueryData(queries.shelf.queryKey, (shelf) =>
      shelf === undefined ? undefined : withStatus(shelf, event.id, event.status),
    );
    if (client.isFetching(queries.shelf) > 0 || changesMore(before, event)) {
      askAgain(queries.shelf.queryKey);
    }
    for (const { queryKey } of WITH_EACH_SONG) askAgain(queryKey);
    askAgain(SONG_TEST); // another song may take its place; costs nothing outside the test
  } else if (event.type === "latest") {
    client.setQueryData(queries.move.queryKey, (move) =>
      move === undefined ? undefined : { ...move, latest: event.latest },
    );
  } else {
    askAgain(queries.limits.queryKey);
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

/** What an event does not say: why a song failed, and what is left for the days to come. */
function changesMore(shelf: Shelf | undefined, { id, status }: SongEvent): boolean {
  const board = shelf?.boards.find((one) => one.songs.some((song) => song.id === id));
  if (board === undefined) return false;
  return status === "failed" || status === "review" || board.kind === "planned";
}

type SongEvent = Extract<MoveEvent, { type: "song" }>;
type Status = SongEvent["status"];

/** The same shelf with one song changed. Everything else stays the same object, so that only
 * this song is drawn again. */
function withStatus(shelf: Shelf, id: number, status: Status): Shelf {
  const board = shelf.boards.find((one) => one.songs.some((song) => song.id === id));
  const before = board?.songs.find((song) => song.id === id);
  if (board === undefined || before === undefined || before.status === status) return shelf;
  const song = { ...before, status, reason: null };
  return {
    ...shelf,
    moved: shelf.moved + Number(status === "moved") - Number(before.status === "moved"),
    boards:
      board.kind === "planned" && status !== "waiting"
        ? withToday(shelf.boards, song)
        : withSong(shelf.boards, song),
  };
}

function withSong(boards: Board[], song: ShelfSong): Board[] {
  return boards.map((board) =>
    board.songs.some((one) => one.id === song.id)
      ? { ...board, songs: board.songs.map((one) => (one.id === song.id ? song : one)) }
      : board,
  );
}

/** A day can have room for more songs than expected. What is done with a song today belongs on
 * today's board, before those that still wait there. */
function withToday(boards: Board[], song: ShelfSong): Board[] {
  if (!boards.some((board) => board.kind === "today")) return withSong(boards, song);
  return boards
    .map((board) => {
      if (board.kind === "today") {
        const place = board.songs.findLastIndex((one) => one.status !== "waiting") + 1;
        return { ...board, songs: board.songs.toSpliced(place, 0, song) };
      }
      const songs = board.songs.filter((one) => one.id !== song.id);
      return songs.length === board.songs.length ? board : { ...board, songs };
    })
    .filter((board) => board.kind === "today" || board.songs.length > 0);
}
