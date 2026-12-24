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
  const waiting = shelf === undefined ? 0 : needsUser(shelf);
  return (
    <header>
      <Link className="name" to="/">
        Segue
      </Link>
      <nav>
        {isOn && pathname !== "/needs-you" && (
          <Link to="/needs-you">Needs you{waiting > 0 && ` (${number(waiting)})`}</Link>
        )}
        {isOn && pathname === "/needs-you" && <Link to="/">Shelf</Link>}
        <Link to="/settings">Settings</Link>
      </nav>
    </header>
  );
}

/** The 5-song test comes before the move, even if it is paused. */
function hasStarted({ state, test_passed }: Move): boolean {
  return test_passed && ["running", "checking", "paused", "finished"].includes(state);
}

function needsUser(shelf: Shelf): number {
  return shelf.boards
    .flatMap((board) => board.songs)
    .filter(({ status }) => status === "review" || status === "failed").length;
}
