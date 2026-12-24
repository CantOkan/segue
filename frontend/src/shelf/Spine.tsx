import { type CSSProperties, memo, useState } from "react";
import type { ShelfSong } from "../api/client";
import { spineLabel } from "../copy/shelf";
import { shadeOf, widthOf } from "./drawing";

interface Props {
  song: ShelfSong;
  /** How many seconds a full board holds. */
  scale: number;
}

interface SpineProps extends Props {
  /** It is wide enough to show its title. */
  isOpen: boolean;
  /** The one of its board that the Tab key leads to. */
  isStop: boolean;
}

/** One song on a board that is a list box: `Board` handles the pointer and the keys. */
export const Spine = memo(function Spine({ song, scale, isOpen, isStop }: SpineProps) {
  const { className, style } = useDrawing(song, scale);
  return (
    <div
      role="option"
      aria-label={spineLabel(song)}
      aria-selected={isStop}
      tabIndex={isStop ? 0 : -1}
      className={isOpen ? `${className} open` : className}
      style={style}
    >
      {isOpen && <bdi className={isUpright(song.title) ? "upright" : undefined}>{song.title}</bdi>}
    </div>
  );
});

/** One song on a phone, where a spine is too narrow for a finger. */
export const DrawnSpine = memo(function DrawnSpine({ song, scale }: Props) {
  return <span {...useDrawing(song, scale)} />;
});

function useDrawing({ status, artist, duration_s }: ShelfSong, scale: number) {
  // Only a song that moves while the page is open slides into place.
  const [last, setLast] = useState(status);
  const [hasArrived, setHasArrived] = useState(false);
  if (status !== last) {
    setLast(status);
    setHasArrived(status === "moved");
  }
  const classes = ["spine", status];
  if (status === "moved") classes.push(`shade-${shadeOf(artist)}`);
  if (hasArrived) classes.push("arrived");
  const width = `${widthOf({ duration_s }, scale).toFixed(3)}%`;
  return { className: classes.join(" "), style: { "--width": width } as CSSProperties };
}

/** Records from Japan, Korea and China have their titles from top to bottom, letter under letter. */
function isUpright(title: string): boolean {
  return /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u.test(title);
}
