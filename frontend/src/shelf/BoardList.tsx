import { memo } from "react";
import type { Board, ShelfSong } from "../api/client";
import { stateName } from "../copy/shelf";
import { Day } from "./Board";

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
          days={board.songs.length}
        />
      ))}
    </tbody>
  );
});

interface RowProps {
  song: ShelfSong;
  /** The board, if this row begins it. */
  dayOf: Board | undefined;
  days: number;
}

const Row = memo(function Row({ song, dayOf, days }: RowProps) {
  return (
    <tr>
      {dayOf && (
        <th scope="rowgroup" rowSpan={days}>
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
      <td className={song.status}>
        {stateName(song.status)}
        {song.reason && <span className="reason">{song.reason}</span>}
      </td>
    </tr>
  );
});
