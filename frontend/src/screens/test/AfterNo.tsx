import { Link } from "react-router";
import type { Service, SongTest } from "../../api/client";
import { ifUnsure, testConsent } from "../../copy/move";
import { Button } from "../../ui/Button";
import { Notice } from "../../ui/Notice";
import { OutsideLink } from "../../ui/OutsideLink";
import { AccessEnded } from "../setup/SignInAgain";
import { YOUTUBE_MUSIC } from "./WhereToLook";

interface Props {
  account: string;
  /** Whether the test liked songs, and did not only fill playlists. */
  wereLikes: boolean;
  /** What the next test adds. */
  songTest: SongTest;
  /** Whether playlists are chosen at all. */
  hasPlaylists: boolean;
  /** A service that Segue has no access to. */
  signedOut: Service | undefined;
  problem: string | undefined;
  onStart: () => void;
}

/** What to check if the songs did not appear, the likeliest cause first. */
export function AfterNo({
  account,
  wereLikes,
  songTest,
  hasPlaylists,
  signedOut,
  problem,
  onStart,
}: Props) {
  const consent = testConsent(songTest);
  return (
    <>
      <ol className="part steps" aria-label="What to check">
        <li>
          <p>
            The account at the top right of{" "}
            <OutsideLink href={YOUTUBE_MUSIC}>YouTube Music</OutsideLink> must be{" "}
            <strong>{account}</strong>.
          </p>
          <p>
            If it is another one, switch to {account} there, or{" "}
            <Link to="/setup">sign in to Google again</Link> with the one you want to use.
          </p>
        </li>
        {wereLikes && (
          <li>
            <p>In YouTube Music’s settings, “Show your liked music from YouTube” must be on.</p>
          </li>
        )}
      </ol>
      <div className="decide">
        {signedOut !== undefined ? (
          <AccessEnded service={signedOut} />
        ) : (
          <>
            {songTest.songs.length > 0 && (
              <>
                <p>
                  Testing again takes the next songs in your list. It will{" "}
                  {consent.charAt(0).toLowerCase() + consent.slice(1)}.
                </p>
                <p>{ifUnsure(hasPlaylists)}</p>
              </>
            )}
            {problem !== undefined && <Notice>{problem}</Notice>}
            <Button kind="main" onClick={onStart}>
              Test again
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
