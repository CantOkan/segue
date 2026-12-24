import { useCallback, useEffect, useRef } from "react";
import type { Board as BoardOfSongs } from "../api/client";
import { daysAfter } from "../copy/shelf";
import { SpotifyLogo } from "../ui/SpotifyLogo";
import { Board } from "./Board";
import { nearestTo, onShelf, scaleOf } from "./drawing";
import { PhoneBoard } from "./PhoneBoard";
import { useIsPhone } from "./useIsPhone";
import "./shelf.css";

/** The songs of a move as records: a board for each day, and on it a spine for each song. */
export function Shelf({ boards }: { boards: BoardOfSongs[] }) {
  const isPhone = useIsPhone();
  const list = useRef<HTMLOListElement>(null);
  const { shown, rest } = onShelf(boards);
  const scale = scaleOf(boards);
  const last = rest.at(-1);

  const shownRef = useRef(shown);
  useEffect(() => {
    shownRef.current = shown;
  });
  // The same function every time, so that a board is only drawn again if its songs change.
  const toOtherBoard = useCallback((from: string, step: 1 | -1, middle: number) => {
    const index = shownRef.current.findIndex((board) => board.starts_at === from) + step;
    const songs = shownRef.current[index]?.songs;
    if (songs === undefined) return;
    const spines = list.current?.querySelectorAll('[role="listbox"]')[index]?.children;
    (spines?.[nearestTo(middle, songs)] as HTMLElement | undefined)?.focus();
  }, []);

  return (
    <>
      <div className="source">
        <SpotifyLogo />
      </div>
      <ol className="shelf" ref={list}>
        {shown.map((board) =>
          isPhone ? (
            <PhoneBoard key={board.starts_at} board={board} scale={scale} />
          ) : (
            <Board key={board.starts_at} board={board} scale={scale} onLeave={toOtherBoard} />
          ),
        )}
        {last && <li className="days-after">{daysAfter(rest.length, new Date(last.starts_at))}</li>}
      </ol>
    </>
  );
}
