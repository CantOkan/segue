import { memo, useState } from "react";
import { boardCounts } from "../copy/shelf";
import { type BoardProps, Day, numbersOf } from "./Board";
import { BoardList } from "./BoardList";
import { DrawnSpine } from "./Spine";

/** A board whose spines are too narrow to tap: all of it is one button that opens its list. */
export const PhoneBoard = memo(function PhoneBoard({ board, scale }: BoardProps) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <li className={`board ${board.kind}`}>
      <h2>
        <button
          type="button"
          aria-expanded={isOpen}
          onClick={() => {
            setIsOpen(!isOpen);
          }}
        >
          <span className="day">
            <Day board={board} />
          </span>{" "}
          <span className="counts">{boardCounts(board.songs).join(", ")}</span>
          <span className="spines" style={numbersOf(board.songs)}>
            {board.songs.map((song) => (
              <DrawnSpine key={song.id} song={song} scale={scale} />
            ))}
          </span>
        </button>
      </h2>
      {isOpen && <BoardList boards={[board]} />}
    </li>
  );
});
