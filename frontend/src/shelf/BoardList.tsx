/* The roles are not redundant: on a phone the parts of the table are drawn as a grid, and then
   browsers forget what they are. */
/* eslint-disable jsx-a11y/no-redundant-roles, jsx-a11y/no-interactive-element-to-noninteractive-role */

import { type ReactNode, memo } from "react";
import { Link } from "react-router";
import type { ShelfSong } from "../api/client";
import { stateName } from "../copy/shelf";
import { DayName, addressOf } from "./Board";
import type { Day } from "./days";

type NamedBoard = Pick<Day, "board" | "name">;

interface Props {
  days: NamedBoard[];
  /** What a screen reader calls the table. */
  label: string;
  /** Whether the first column says which day it is. */
  withDays?: boolean;
}

/** The same songs as on the shelf, in the same order, as a table. */
export function BoardList({ days, label, withDays = false }: Props) {
  return (
    <table role="table" aria-label={label} className="songs-of-days">
      <thead role="rowgroup">
        <tr role="row">
          {withDays && <Heading>Day</Heading>}
          <Heading>Title</Heading>
          <Heading>Artist</Heading>
          <Heading>State</Heading>
        </tr>
      </thead>
      {days.map(({ board, name }) => (
        <DayRows key={board.starts_at} board={board} name={name} withDay={withDays} />
      ))}
    </table>
  );
}

function Heading({ children }: { children: string }) {
  return (
    <th role="columnheader" scope="col">
      {children}
    </th>
  );
}

const DayRows = memo(function DayRows({ board, name, withDay }: NamedBoard & { withDay: boolean }) {
  return (
    <tbody role="rowgroup">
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
    <tr role="row">
      {day && (
        <th role="rowheader" scope="rowgroup" rowSpan={rows}>
          <span className="day">{day}</span>
        </th>
      )}
      <td role="cell">
        <bdi className="title">{song.title}</bdi>
      </td>
      <td role="cell">
        <bdi>{song.artist}</bdi>
      </td>
      <td role="cell">
        {address === undefined ? <span>{state}</span> : <Link to={address}>{state}</Link>}
        {song.reason && <span className="reason">{song.reason}</span>}
      </td>
    </tr>
  );
});
