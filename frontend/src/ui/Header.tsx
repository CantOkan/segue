import { useQuery } from "@tanstack/react-query";
import { Link, useLocation } from "react-router";
import type { Move, Shelf } from "../api/client";
import { queries } from "../api/queries";
import { number } from "../copy/words";

export function Header() {
  const { pathname } = useLocation();
  const { data: move } = useQuery(queries.move);
  const isOn = move !== undefined && hasStarted(move);
  const { data: shelf } = useQuery({ ...queries.shelf, enabled: isOn });
  // After the clean-up nothing can be chosen any more.
  const hasLeft = pathname === "/needs-you" || move?.cleaned_up;
  const isResult = pathname === "/finished";
  const waiting = shelf === undefined ? 0 : needsUser(shelf);
  return (
    <header>
      <Link className="name" to="/">
        Segue
      </Link>
      <nav>
        {isOn && !hasLeft && (
          <Link to="/needs-you">Needs you{waiting > 0 && ` (${number(waiting)})`}</Link>
        )}
        {isOn && hasLeft && !isResult && (
          <Link to="/">{move.state === "finished" ? "Result" : "Shelf"}</Link>
        )}
        <Link to="/settings">Settings</Link>
      </nav>
    </header>
  );
}

/** The 5-song test comes before the move, even if it is paused. The user can end both. */
function hasStarted({ state, test_passed }: Move): boolean {
  if (state === "finished") return true;
  return test_passed && ["running", "checking", "paused"].includes(state);
}

function needsUser(shelf: Shelf): number {
  return shelf.boards
    .flatMap((board) => board.songs)
    .filter(({ status }) => status === "review" || status === "failed").length;
}
