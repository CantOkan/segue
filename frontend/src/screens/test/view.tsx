import type { ReactNode } from "react";
import type { Move, MoveState, Shelf, ShelfSong, SongTest } from "../../api/client";
import { pauseReason } from "../../copy/move";
import { count } from "../../copy/words";
import { WhereToLook } from "./WhereToLook";

export type View =
  | "nothing chosen"
  | "nothing left"
  | "before"
  | "after no"
  | "testing"
  | "paused"
  | "question"
  | "nothing added";

export function viewOf(
  { songs, state }: SongTest & { state: MoveState },
  shelf: Shelf,
  saidNo: boolean,
): View {
  if (state === "testing" || state === "paused") return state;
  if (state === "test_check") return songs.length > 0 ? "question" : "nothing added";
  if (saidNo) return "after no";
  if (songs.length > 0) return "before";
  return shelf.total === 0 ? "nothing chosen" : "nothing left";
}

/** The songs that the page is about, in the order they are moved. */
export function songsOf(view: View, songTest: SongTest, shelf: Shelf): ShelfSong[] {
  const all = shelf.boards.flatMap((board) => board.songs);
  const isInTest = ({ id }: ShelfSong) => songTest.songs.includes(id);
  // Before the move starts, only the test can have done something with a song.
  const isDone = ({ status }: ShelfSong) => status !== "waiting";
  if (view === "before" || view === "question") return all.filter(isInTest);
  if (view === "nothing added") return all.filter(isDone);
  return all.filter((song) => isDone(song) || isInTest(song));
}

interface HeadingFacts {
  songTest: SongTest;
  move: Move;
  /** Whether the test that the person said "No" to has liked songs. */
  wereLikes: boolean;
  /** To Google. */
  isSignedIn: boolean;
}

/** What is going on, and what that means. */
export function headingOf(
  view: View,
  { songTest, move, wereLikes, isSignedIn }: HeadingFacts,
): { title: string; lead?: ReactNode } {
  switch (view) {
    case "nothing chosen":
      return { title: "Nothing is chosen yet" };
    case "nothing left":
      return {
        title: "There is no song left to test",
        lead: "Segue has tried every song you chose.",
      };
    case "before":
      return {
        title: `Test with ${count(songTest.songs.length, "song")} first`,
        lead: (
          <>
            Segue adds them to{" "}
            {move.account_name === null ? (
              "YouTube"
            ) : (
              <>
                the YouTube account <strong>{move.account_name}</strong>
              </>
            )}
            . You then check whether they appear in YouTube Music. Nothing else is moved until you
            say yes.
          </>
        ),
      };
    case "after no":
      return {
        title: "The songs didn’t appear",
        lead: wereLikes
          ? "Two things can be the cause. Check them, then test again."
          : "Another account can be the cause. Check it, then test again.",
      };
    case "testing":
      return { title: "Adding the test songs to YouTube" };
    case "paused":
      return { title: "The test is paused", lead: pauseReason(move.pause_reason, isSignedIn) };
    case "question":
      return {
        title: "Did these songs appear in YouTube Music?",
        lead: (
          <>
            Look in <WhereToLook songTest={songTest} />. It can take a minute until they show up,
            and you have to reload that page.
          </>
        ),
      };
    case "nothing added":
      return {
        title: "None of these songs could be added",
        lead: "You can deal with them later, once the move is on.",
      };
  }
}
