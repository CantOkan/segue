import { memo } from "react";
import { Link } from "react-router";
import type { Board, ShelfSong } from "../api/client";
import { stateName } from "../copy/shelf";
import { Day, addressOf } from "./Board";

interface Props {
  boards: Board[];
  /** Whether the first column says which day it is. */
  withDays?: boolean;
}

/** The same songs as on the shelf, in the same order, as a table. */
export function BoardList({ boards, withDays = false }: Props) {
  return (
    <table className="songs-of-days">
      <thead>
        <tr>
          {withDays && <th scope="col">Day</th>}
          <th scope="col">Title</th>
          <th scope="col">Artist</th>
          <th scope="col">State</th>
        </tr>
      </thead>
      {boards.map((board) => (
        <DayRows key={board.starts_at} board={board} withDay={withDays} />
      ))}
    </table>
  );
}

const DayRows = memo(function DayRows({ board, withDay }: { board: Board; withDay: boolean }) {
  return (
    <tbody className={board.kind}>
      {board.songs.map((song, index) => (
        <Row
          key={song.id}
          song={song}
          dayOf={withDay && index === 0 ? board : undefined}
          rows={board.songs.length}
        />
      ))}
    </tbody>
  );
});

interface RowProps {
  song: ShelfSong;
  /** The board, if this row begins it. */
  dayOf: Board | undefined;
  /** How many rows the day has. */
  rows: number;
}

const Row = memo(function Row({ song, dayOf, rows }: RowProps) {
  const address = addressOf(song);
  const state = stateName(song.status);
  return (
    <tr>
      {dayOf && (
        <th scope="rowgroup" rowSpan={rows}>
          <span className="day">
            <Day board={dayOf} />
          </span>
        </th>
      )}
      <td>
        <bdi className="title">{song.title}</bdi>
      </td>
      <td>
        <bdi>{song.artist}</bdi>
      </td>
      <td>
        {address === undefined ? <span>{state}</span> : <Link to={address}>{state}</Link>}
        {song.reason && <span className="reason">{song.reason}</span>}
      </td>
    </tr>
  );
});
