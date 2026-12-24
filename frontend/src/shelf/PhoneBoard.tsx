import { memo, useState } from "react";
import { boardName } from "../copy/days";
import { boardCounts } from "../copy/shelf";
import { type BoardProps, DayName, numbersOf } from "./Board";
import { BoardList } from "./BoardList";
import { DrawnSpine } from "./Spine";

/** A board whose spines are too narrow to tap: all of it is one button that opens its list. */
export const PhoneBoard = memo(function PhoneBoard({
  board,
  name,
  size,
  scale,
  arrivals,
}: BoardProps) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <li className={`board ${board.kind} ${size}`}>
      <h2>
        <button
          type="button"
          aria-expanded={isOpen}
          onClick={() => {
            setIsOpen(!isOpen);
          }}
        >
          <span className="day">
            <DayName name={name} startsAt={board.starts_at} />
          </span>{" "}
          <span className="counts">{boardCounts(board.songs).join(", ")}</span>
          <span className="spines" style={numbersOf(board.songs)}>
            {board.songs.map((song) => (
              <DrawnSpine key={song.id} song={song} scale={scale} arrivals={arrivals} />
            ))}
          </span>
        </button>
      </h2>
      {isOpen && (
        <BoardList days={[{ board, name }]} label={boardName(name, new Date(board.starts_at))} />
      )}
    </li>
  );
});
