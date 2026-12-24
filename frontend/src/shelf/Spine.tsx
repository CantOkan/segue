import { type CSSProperties, memo, useState } from "react";
import type { ShelfSong } from "../api/client";
import { spineLabel } from "../copy/shelf";
import { cssWidth, shadeOf } from "./drawing";

interface Props {
  song: ShelfSong;
  /** How many seconds a full board holds. */
  scale: number;
  /** The songs that have just moved. The same set every time. */
  arrivals: ReadonlySet<number>;
}

interface SpineProps extends Props {
  /** It is wide enough to show its title, if it is high enough too. */
  isOpen: boolean;
  /** Whether it is. */
  hasTitle: boolean;
  /** The one of its board that the Tab key leads to. */
  isStop: boolean;
}

/** One song on a board that is a list box: `Board` handles the pointer and the keys. */
export const Spine = memo(function Spine({
  song,
  isOpen,
  hasTitle,
  isStop,
  ...drawing
}: SpineProps) {
  const { className, style } = useDrawing({ song, ...drawing });
  return (
    <div
      role="option"
      data-song={song.id}
      aria-label={spineLabel(song)}
      aria-selected={undefined} // "false" would be read out too
      tabIndex={isStop ? 0 : -1}
      className={isOpen ? `${className} open` : className}
      style={style}
    >
      {isOpen && hasTitle && (
        <bdi className={isUpright(song.title) ? "upright" : undefined}>{song.title}</bdi>
      )}
    </div>
  );
});

/** One song on a phone, where a spine is too narrow for a finger. */
export const DrawnSpine = memo(function DrawnSpine(props: Props) {
  return <span {...useDrawing(props)} />;
});

function useDrawing({ song, scale, arrivals }: Props) {
  const { id, status, artist, duration_s } = song;
  // Only a song that moves while the page is open slides into place, also on another board.
  const [last, setLast] = useState(status);
  const [hasArrived, setHasArrived] = useState(() => status === "moved" && arrivals.has(id));
  if (status !== last) {
    setLast(status);
    setHasArrived(status === "moved");
  }
  const classes = ["spine", status];
  if (status === "moved") classes.push(`shade-${shadeOf(artist)}`);
  if (hasArrived) classes.push("arrived");
  const style = { "--width": cssWidth({ duration_s }, scale) } as CSSProperties;
  return { className: classes.join(" "), style };
}

/** Records from Japan, Korea and China have their titles from top to bottom, letter under letter. */
function isUpright(title: string): boolean {
  return /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u.test(title);
}
