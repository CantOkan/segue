import type { ShelfSong } from "../../api/client";
import { SpotifyLogo } from "../../ui/SpotifyLogo";

const STATES: Record<ShelfSong["status"], string> = {
  moved: "Added",
  waiting: "Waiting",
  review: "Needs your choice later",
  failed: "Could not be added",
  skipped: "Skipped",
};

/** The songs of the test, with what became of each if `withStates`. */
export function TestSongs({ songs, withStates }: { songs: ShelfSong[]; withStates?: boolean }) {
  return (
    <>
      <SpotifyLogo />
      <ul className="rows songs" aria-label="The test songs">
        {songs.map((song) => (
          <li key={song.id}>
            <bdi className="title">{song.title}</bdi>
            <bdi>{song.artist}</bdi>
            {withStates && <span className="state">{STATES[song.status]}</span>}
            {withStates && song.reason && <span className="reason">{song.reason}</span>}
          </li>
        ))}
      </ul>
    </>
  );
}
