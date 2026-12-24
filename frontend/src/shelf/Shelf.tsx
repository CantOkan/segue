import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import { arrivalsOf } from "../api/arrivals";
import { daysAfter, earlierDays } from "../copy/shelf";
import { Button } from "../ui/Button";
import { SpotifyLogo } from "../ui/SpotifyLogo";
import { Board } from "./Board";
import type { Day } from "./days";
import { nearestTo, onShelf, scaleOf } from "./drawing";
import { PhoneBoard } from "./PhoneBoard";
import { useFocusOnSong } from "./useFocusOnSong";
import { useIsPhone } from "./useIsPhone";
import "./shelf.css";

/** The songs of a move as records: a board for each day, and on it a spine for each song. */
export function Shelf({ days }: { days: Day[] }) {
  const isPhone = useIsPhone();
  const arrivals = arrivalsOf(useQueryClient());
  const list = useRef<HTMLOListElement>(null);
  const [showsEarlier, setShowsEarlier] = useState(false);
  const { before, shown: shownAtFirst, after } = onShelf(days);
  const shown = showsEarlier ? [...before, ...shownAtFirst] : shownAtFirst;
  const scale = scaleOf(days.map((day) => day.board));
  const last = after.at(-1)?.board;

  const shownRef = useRef(shown);
  useEffect(() => {
    shownRef.current = shown;
  });
  // The same function every time, so that a board is only drawn again if its songs change.
  const toOtherBoard = useCallback((from: string, step: 1 | -1, middle: number) => {
    const index = shownRef.current.findIndex((day) => day.board.starts_at === from) + step;
    const songs = shownRef.current[index]?.board.songs;
    if (songs === undefined) return;
    const spines = list.current?.querySelectorAll('[role="listbox"]')[index]?.children;
    (spines?.[nearestTo(middle, songs)] as HTMLElement | undefined)?.focus();
  }, []);
  const keepFocus = useFocusOnSong(list);

  return (
    <>
      <div className="source">
        <SpotifyLogo />
      </div>
      <ol className="shelf" ref={list} {...keepFocus}>
        {before.length > 0 && (
          <li className="days-before">
            <Button
              kind="text"
              onClick={() => {
                setShowsEarlier(!showsEarlier);
              }}
            >
              {earlierDays(before.length, showsEarlier)}
            </Button>
          </li>
        )}
        {shown.map((day) => {
          const props = { ...day, scale, arrivals };
          return isPhone ? (
            <PhoneBoard key={day.board.starts_at} {...props} />
          ) : (
            <Board key={day.board.starts_at} {...props} onLeave={toOtherBoard} />
          );
        })}
        {last && (
          <li className="days-after">{daysAfter(after.length, new Date(last.starts_at))}</li>
        )}
      </ol>
    </>
  );
}
