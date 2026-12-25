import { useRef, useState } from "react";
import { ApiError } from "../../api/client";

/** What was sent last about a song, until the server has accepted it. */
export interface Sent {
  title: string;
  /** The link, if that is what was sent. */
  link: string | undefined;
  isBusy: boolean;
  /** Why it was refused. */
  problem?: string;
  /** The part of the page on which the song was when this was sent, and later when the refusal came.
   * Undefined if it was on none. */
  place: string | undefined;
  /** The song had left its part when the refusal came. So this is not for its row, if it has one. */
  isGone: boolean;
}

interface Request {
  song: { track_id: number; title: string };
  link?: string;
  ask: () => Promise<unknown>;
  onDone: () => void;
}

/** One request at a time for each song. The page keeps them, not the row of the song: when the
 * answer comes, that can be closed or gone. If the server refuses something, `askAgain` comes
 * first, so that the reason never stands next to something that is no longer true.
 *
 * `placeOf`: the part of the page on which a song is now. */
export function useSent(
  askAgain: () => Promise<unknown>,
  placeOf: (id: number) => string | undefined,
) {
  const [sent, setSent] = useState<ReadonlyMap<number, Sent>>(new Map());
  const busyRef = useRef(new Set<number>());

  const forget = (songs: number[]) => {
    setSent(
      (before) => new Map([...before].filter(([id, one]) => one.isBusy || !songs.includes(id))),
    );
  };

  // A refusal is over as soon as its song is somewhere else than when it came. The song can leave
  // the page or come back to it, for example because it could not be moved, and then the old refusal
  // says nothing any more.
  const over = [...sent].filter(
    ([id, one]) => one.problem !== undefined && one.place !== placeOf(id),
  );
  if (over.length > 0) forget(over.map(([id]) => id));

  const note = (id: number, what: Sent | undefined) => {
    setSent((before) => {
      const after = new Map(before);
      if (what) after.set(id, what);
      else after.delete(id);
      return after;
    });
  };

  async function act({ song, link, ask, onDone }: Request) {
    const { track_id: id, title } = song;
    if (busyRef.current.has(id)) return;
    busyRef.current.add(id);
    // Whoever goes on has read what stands above the list.
    setSent((before) => new Map([...before].filter(([, one]) => !one.isGone)));
    const before = placeOf(id);
    note(id, { title, link, isBusy: true, place: before, isGone: false });
    try {
      await ask();
      note(id, undefined);
      onDone();
    } catch (error) {
      if (error instanceof ApiError && error.isAnswer) await askAgain();
      const problem = (error as Error).message;
      const place = placeOf(id);
      note(id, { title, link, isBusy: false, problem, place, isGone: place !== before });
    } finally {
      busyRef.current.delete(id);
    }
  }

  return {
    /** For the rows of the songs. */
    sent: new Map([...sent].filter(([, one]) => !one.isGone)) as ReadonlyMap<number, Sent>,
    /** For the place above them. */
    gone: [...sent].filter(([, one]) => one.isGone),
    send: (request: Request) => void act(request),
    /** These songs are tried again, so what was refused before says nothing any more. */
    forget,
  };
}
