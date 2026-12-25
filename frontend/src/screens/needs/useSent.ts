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
  /** The song was gone from the page when the refusal came. */
  isGone: boolean;
}

interface Request {
  song: { track_id: number; title: string };
  link?: string;
  ask: () => Promise<unknown>;
  onDone: () => void;
  /** Whether the song still needs the user, as far as the page knows. */
  isStillThere: () => boolean;
}

/** One request at a time for each song. The page keeps them, not the row of the song: when the
 * answer comes, that can be closed or gone. If the server refuses something, `askAgain` comes
 * first, so that the reason never stands next to something that is no longer true. */
export function useSent(askAgain: () => Promise<unknown>) {
  const [sent, setSent] = useState<ReadonlyMap<number, Sent>>(new Map());
  const busyRef = useRef(new Set<number>());

  const note = (id: number, what: Sent | undefined) => {
    setSent((before) => {
      const after = new Map(before);
      if (what) after.set(id, what);
      else after.delete(id);
      return after;
    });
  };

  async function act({ song, link, ask, onDone, isStillThere }: Request) {
    const { track_id: id, title } = song;
    if (busyRef.current.has(id)) return;
    busyRef.current.add(id);
    // Whoever goes on has read what stands above the list.
    setSent((before) => new Map([...before].filter(([, one]) => !one.isGone)));
    note(id, { title, link, isBusy: true, isGone: false });
    try {
      await ask();
      note(id, undefined);
      onDone();
    } catch (error) {
      if (error instanceof ApiError && error.isAnswer) await askAgain();
      const problem = (error as Error).message;
      note(id, { title, link, isBusy: false, problem, isGone: !isStillThere() });
    } finally {
      busyRef.current.delete(id);
    }
  }

  return {
    sent,
    send: (request: Request) => void act(request),
    /** All songs are tried again, so what was refused before says nothing any more. */
    forget: () => {
      setSent((before) => new Map([...before].filter(([, one]) => one.isBusy)));
    },
  };
}
