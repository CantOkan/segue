import { type FocusEvent, type RefObject, useEffect, useRef } from "react";

interface Focused {
  song: string;
  board: Element;
  /** Its place on the board, for when it is gone. */
  index: number;
}

/** Keeps the focus on a song when its spine is taken away, because the song is on another board
 * now. If the song is gone, the nearest one of its board gets the focus. Without that board, `Page`
 * gives it to the heading. */
export function useFocusOnSong(shelf: RefObject<HTMLElement | null>) {
  const focusedRef = useRef<Focused>(null);

  useEffect(() => {
    if (focusedRef.current === null) return;
    const { song, board, index } = focusedRef.current;
    const spine = shelf.current?.querySelector<HTMLElement>(`[data-song="${song}"]`);
    if (document.activeElement !== document.body) {
      focusedRef.current = focusedOn(spine);
      return;
    }
    focusedRef.current = null;
    const nearest = board.children[Math.min(index, board.children.length - 1)];
    (spine ?? (nearest as HTMLElement | undefined))?.focus();
  });

  return {
    onFocus: (event: FocusEvent) => {
      focusedRef.current = focusedOn(event.target.closest<HTMLElement>("[data-song]"));
    },
    onBlur: () => {
      focusedRef.current = null;
    },
  };
}

function focusedOn(spine: HTMLElement | null | undefined): Focused | null {
  const board = spine?.parentElement;
  const song = spine?.dataset.song;
  if (!spine || !board || song === undefined) return null;
  return { song, board, index: [...board.children].indexOf(spine) };
}
