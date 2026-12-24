import { type ReactNode, memo } from "react";
import { Link } from "react-router";
import type { ShelfSong } from "../api/client";
import { stateName } from "../copy/shelf";
import { DayName, addressOf } from "./Board";
import type { Day } from "./days";

type NamedBoard = Pick<Day, "board" | "name">;

interface Props {
  days: NamedBoard[];
  /** Whether the first column says which day it is. */
  withDays?: boolean;
}

/** The same songs as on the shelf, in the same order, as a table. */
export function BoardList({ days, withDays = false }: Props) {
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
      {days.map(({ board, name }) => (
        <DayRows key={board.starts_at} board={board} name={name} withDay={withDays} />
      ))}
    </table>
  );
}

const DayRows = memo(function DayRows({ board, name, withDay }: NamedBoard & { withDay: boolean }) {
  return (
    <tbody>
      {board.songs.map((song, index) => (
        <Row
          key={song.id}
          song={song}
          day={
            withDay && index === 0 ? <DayName name={name} startsAt={board.starts_at} /> : undefined
          }
          rows={board.songs.length}
        />
      ))}
    </tbody>
  );
});

interface RowProps {
  song: ShelfSong;
  /** The name of the day, if this row begins it. */
  day: ReactNode;
  /** How many rows the day has. */
  rows: number;
}

const Row = memo(function Row({ song, day, rows }: RowProps) {
  const address = addressOf(song);
  const state = stateName(song.status);
  return (
    <tr>
      {day && (
        <th scope="rowgroup" rowSpan={rows}>
          <span className="day">{day}</span>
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
