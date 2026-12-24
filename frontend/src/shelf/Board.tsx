import {
  type CSSProperties,
  type FocusEvent,
  type KeyboardEvent,
  type MouseEvent,
  type PointerEvent,
  memo,
  useState,
} from "react";
import { useNavigate } from "react-router";
import type { ShelfSong } from "../api/client";
import { type BoardName, boardName, timeOf } from "../copy/days";
import { boardCounts, stateName } from "../copy/shelf";
import type { Day } from "./days";
import { cssWidth, middleOf } from "./drawing";
import { Spine } from "./Spine";

export interface BoardProps extends Day {
  /** How many seconds a full board holds. */
  scale: number;
  /** The songs that have just moved. The same set every time. */
  arrivals: ReadonlySet<number>;
}

interface Props extends BoardProps {
  /** Gives the focus to the spine at this place on the board above (-1) or below (1). */
  onLeave: (board: string, step: 1 | -1, middle: number) => void;
}

/** The songs of one day. One stop of the Tab key; the arrow keys go from spine to spine. */
export const Board = memo(function Board({ board, name, size, scale, arrivals, onLeave }: Props) {
  const navigate = useNavigate();
  const { songs } = board;
  // Songs by their ID, because the order can change when the shelf is read again.
  const [pointed, setPointed] = useState<number>();
  const [focused, setFocused] = useState<number>();
  const [lastFocused, setLastFocused] = useState<number>();
  const stop = songs.find((song) => song.id === lastFocused) ?? songs[0];
  const openId = pointed ?? focused;
  const open = songs.find((song) => song.id === openId);
  const counts = boardCounts(songs);

  /** The song whose spine this event is about. */
  const songOf = (event: { target: EventTarget; currentTarget: HTMLElement }) => {
    const spine = (event.target as Element).closest('[role="option"]');
    return spine === null ? undefined : songs[[...event.currentTarget.children].indexOf(spine)];
  };

  const goTo = (song: ShelfSong | undefined) => {
    const address = song && addressOf(song);
    if (address !== undefined) void navigate(address);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const song = songOf(event);
    if (song === undefined || event.altKey || event.ctrlKey || event.metaKey) return;
    const index = songs.indexOf(song);
    const places: Partial<Record<string, number>> = {
      ArrowLeft: index - 1,
      ArrowRight: index + 1,
      Home: 0,
      End: songs.length - 1,
    };
    const place = places[event.key];
    if (place !== undefined) {
      (event.currentTarget.children[place] as HTMLElement | undefined)?.focus();
    } else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      onLeave(board.starts_at, event.key === "ArrowUp" ? -1 : 1, middleOf(songs, index));
    } else if (event.key === "Enter") {
      goTo(song);
    } else {
      return;
    }
    event.preventDefault(); // the page does not scroll
  };

  return (
    <li className={`board ${board.kind} ${size}`}>
      <h2>
        <DayName name={name} startsAt={board.starts_at} />
      </h2>
      <div
        role="listbox"
        aria-orientation="horizontal"
        // Nothing can be selected here. But where one option can be, browsers say that the one with
        // the focus is, and a screen reader would add "selected" to every spine.
        aria-multiselectable
        tabIndex={-1} // the spines are what gets the focus
        aria-label={[boardName(name, new Date(board.starts_at)), ...counts].join(", ")}
        className="spines"
        style={open ? { ...numbersOf(songs), ...roomFor(open, scale) } : numbersOf(songs)}
        onPointerOver={(event: PointerEvent<HTMLDivElement>) => {
          setPointed(songOf(event)?.id);
        }}
        onPointerLeave={() => {
          setPointed(undefined);
        }}
        onFocus={(event: FocusEvent<HTMLDivElement>) => {
          const song = songOf(event);
          if (song === undefined) return;
          setFocused(song.id);
          setLastFocused(song.id);
        }}
        onBlur={() => {
          setFocused(undefined);
        }}
        onClick={(event: MouseEvent<HTMLDivElement>) => {
          goTo(songOf(event));
        }}
        onKeyDown={onKeyDown}
      >
        {songs.map((song) => (
          <Spine
            key={song.id}
            song={song}
            scale={scale}
            arrivals={arrivals}
            isOpen={song === open}
            hasTitle={size !== "low"}
            isStop={song === stop}
          />
        ))}
      </div>
      <div className="beside">
        <p className={open ? "counts covered" : "counts"}>
          {counts.map((one) => (
            <span key={one}>{one}</span>
          ))}
        </p>
        {open && (
          // A screen reader has just heard the same from the spine.
          <p className="reading" aria-hidden="true">
            <bdi className="title">{open.title}</bdi>
            <bdi>{open.artist}</bdi>
            <span>{stateName(open.status)}</span>
          </p>
        )}
      </div>
    </li>
  );
});

/** Where the user can decide about a song, if there is something to decide. */
export function addressOf(song: ShelfSong): string | undefined {
  return needsUser(song) ? `/needs-you#song-${song.id}` : undefined;
}

function needsUser({ status }: ShelfSong): boolean {
  return status === "review" || status === "failed";
}

/** A date is in the language of the browser, the rest of the page is not. */
export function DayName({ name, startsAt }: { name: BoardName; startsAt: string }) {
  const start = new Date(startsAt);
  if (name === "today") return boardName(name, start);
  if (name === "later") {
    return (
      <>
        Today, <span className="from">from {timeOf(start)}</span>
      </>
    );
  }
  return (
    <time dateTime={startsAt} lang={navigator.language}>
      {boardName(name, start)}
    </time>
  );
}

/** An open spine is wide enough for its title, and never narrower than it was. Otherwise it could
 * leave the pointer, close, and open again. */
function roomFor(song: ShelfSong, scale: number): CSSProperties {
  return { "--open": `max(26px, ${cssWidth(song, scale)})` } as CSSProperties;
}

/** For the narrowest that a spine can get, which the style sheet works out. */
export function numbersOf(songs: ShelfSong[]): CSSProperties {
  const raised = songs.filter(needsUser).length;
  return { "--raised": raised, "--others": songs.length - raised } as CSSProperties;
}
