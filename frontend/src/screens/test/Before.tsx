import { Link } from "react-router";
import type { Service, ShelfSong, SongTest } from "../../api/client";
import { testConsent, testPlaylists } from "../../copy/move";
import { Button } from "../../ui/Button";
import { Notice } from "../../ui/Notice";
import { AccessEnded } from "../setup/SignInAgain";
import { TestSongs } from "./TestSongs";

interface Props {
  songTest: SongTest;
  songs: ShelfSong[];
  /** Whether playlists are chosen at all. The next songs can be in others than these. */
  hasPlaylists: boolean;
  /** A service that Segue has no access to. */
  signedOut: Service | undefined;
  problem: string | undefined;
  onStart: () => void;
}

/** What the test will do, and the consent to it. */
export function Before({ songTest, songs, hasPlaylists, signedOut, problem, onStart }: Props) {
  const playlists = testPlaylists(songTest);
  return (
    <>
      <TestSongs songs={songs} />
      {playlists !== undefined && <p>{playlists}</p>}
      <p>
        If Segue isn’t sure which video is the right one, it takes the next song instead
        {hasPlaylists && ", and any chosen playlists that song is in"}.
      </p>
      <p>Segue never removes anything from YouTube, but you can do that there yourself.</p>
      <div className="decide">
        {signedOut !== undefined ? (
          <AccessEnded service={signedOut} />
        ) : (
          <>
            {problem !== undefined && <Notice>{problem}</Notice>}
            <Button kind="main" onClick={onStart}>
              {testConsent(songTest)}
            </Button>
          </>
        )}
        <Link className="button text" to="/choose">
          Change what to move
        </Link>
      </div>
    </>
  );
}
