import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment } from "react";
import { Link, Navigate } from "react-router";
import { type ByHandItem, type Shelf, type ShelfSong, api } from "../api/client";
import { queries } from "../api/queries";
import { allTickedOff, leftToYou } from "../copy/byHand";
import { Button } from "../ui/Button";
import { LibraryToKeep } from "../ui/LibraryDownload";
import { Notice } from "../ui/Notice";
import { Page } from "../ui/Page";
import { SpotifyLogo } from "../ui/SpotifyLogo";
import { useAction } from "../ui/useAction";
import { EndOfAccess } from "./end/EndOfAccess";
import { type Result, canCancelSpotify, reasonsToKeepSpotify, resultOf } from "./finished/result";
import {
  type Part,
  addedByUser,
  alsoSkipped,
  checkText,
  checkingAdds,
  finishedTitle,
  leftOut,
  leftTitle,
  newSongsNeedACheck,
  onlySkipped,
  reasonText,
  toSettle,
  whyLeft,
} from "./finished/sentences";
import { AccessEnded } from "./setup/SignInAgain";
import "./finished/finished.css";

/** What has become of the move, and whether Spotify can go. */
export function Finished() {
  const move = useQuery(queries.move);
  const isFinished = move.data?.state === "finished";
  const shelf = useQuery({ ...queries.shelf, enabled: isFinished });
  const byHand = useQuery({ ...queries.byHand, enabled: isFinished });
  const library = useQuery({ ...queries.library, enabled: isFinished });

  if (move.data && !isFinished) return <Navigate to="/" replace />;
  const error = move.error ?? shelf.error ?? byHand.error ?? library.error;
  if (error) {
    return (
      <Page title="The result can’t be shown">
        <Notice>{error.message}</Notice>
      </Page>
    );
  }
  // Older answers can say that all is well when it is not any more.
  if ([move, shelf, byHand, library].some((one) => !one.isFetchedAfterMount)) return null;
  if (!move.data || !shelf.data || !byHand.data || !library.data) return null;

  const { report, finished_at: when, cleaned_up } = move.data;
  const result = resultOf(move.data, shelf.data, byHand.data);
  return (
    <Page title={finishedTitle(result)} lead={checkText({ result, report, when }).map(linked)}>
      <Verdict
        isOver={cleaned_up}
        result={result}
        byHand={byHand.data}
        leftOut={leftOut(library.data)}
      />
      {!cleaned_up && <SongsLeft shelf={shelf.data} />}
      <EndOfAccess move={move.data} isNext={canCancelSpotify(result)} />
    </Page>
  );
}

function linked(part: Part, index: number) {
  if (typeof part === "string") return part;
  return (
    <Link key={index} to="/by-hand">
      {part.byHand}
    </Link>
  );
}

interface VerdictProps {
  result: Result;
  /** After the clean-up. */
  isOver: boolean;
  byHand: ByHandItem[];
  /** The lists that the user did not choose, if there are any. */
  leftOut: string | undefined;
}

/** The sentence that all of this was for, or what speaks against it. Under it is what stays on
 * Spotify without being a reason. */
function Verdict({ result, isOver, byHand, leftOut }: VerdictProps) {
  const isDone = canCancelSpotify(result);
  const { skipped, addedByUser: added } = result;
  const addedText = added > 0 && addedByUser(added);
  // The ticks on the list count here, so whenever it has entries there is a way to it.
  const toAdd = leftToYou(byHand) ?? (byHand.length > 0 && !addedText ? allTickedOff : undefined);
  const also = [
    skipped > 0 && isDone && onlySkipped(skipped),
    skipped > 0 && !isDone && isOver && alsoSkipped(skipped), // before, the list of songs says it
    leftOut,
  ].filter(Boolean);
  return (
    <section className="part finished">
      {isDone ? (
        <h2>You can cancel Spotify Premium now.</h2>
      ) : (
        <>
          <h2>Keep Spotify Premium for now:</h2>
          <ul className="reasons">
            {reasonsToKeepSpotify(result).map((reason) => (
              <li key={reason.kind}>
                {reasonText(reason, isOver)}
                {reason.kind === "spotify-in-part" && !isOver && toSettle(result).map(linked)}
              </li>
            ))}
          </ul>
        </>
      )}
      {toAdd !== undefined && (
        <p>
          <Link to="/by-hand">{toAdd}</Link>
        </p>
      )}
      {(addedText || also.length > 0) && (
        <p>
          {toAdd === undefined && addedText ? <Link to="/by-hand">{addedText}</Link> : addedText}{" "}
          {also.join(" ")}
        </p>
      )}
      {!isOver && (
        <>
          <LibraryToKeep />
          <NextSteps result={result} />
        </>
      )}
    </section>
  );
}

function NextSteps({ result }: { result: Result }) {
  const client = useQueryClient();
  const connections = useQuery(queries.connections);
  const { problem, run } = useAction();

  const needsUser = result.review + result.failed + result.missing > 0;
  const isChecked = result.isSpotifyChecked && result.isYouTubeChecked;
  const canCheck = !isChecked || !needsUser; // a check follows every choice and retry by itself
  const ended = canCheck && connections.data?.find((one) => one.status !== "connected");
  const kind = isChecked ? "plain" : "main";
  const checkAgain = () => {
    run(
      async () => {
        client.setQueryData(queries.move.queryKey, await api.checkAgain());
      },
      { askAgain: () => connections.refetch() },
    );
  };
  return (
    <>
      {canCheck && <p>{canCancelSpotify(result) ? newSongsNeedACheck : checkingAdds}</p>}
      {problem !== undefined && <Notice>{problem}</Notice>}
      <div className="decide">
        {ended && <AccessEnded service={ended.service} kind={kind} />}
        {canCheck && !ended && (
          <Button kind={kind} onClick={checkAgain}>
            Check again
          </Button>
        )}
        {needsUser && (
          <Link className={`button ${isChecked ? "main" : "plain"}`} to="/needs-you">
            {result.review > 0 ? "Choose videos" : "Retry or choose another video"}
          </Link>
        )}
      </div>
    </>
  );
}

const ORDER: ShelfSong["status"][] = ["review", "failed", "waiting", "skipped"];

/** One list for each reason, because many songs have the same one. */
function SongsLeft({ shelf }: { shelf: Shelf }) {
  const all = shelf.boards.flatMap((board) => board.songs);
  const songs = ORDER.flatMap((status) => all.filter((song) => song.status === status));
  if (songs.length === 0) return null;
  const reasons = [...new Set(songs.map(whyLeft))];
  return (
    <section className="finished left" aria-labelledby="left">
      <h2 id="left">{leftTitle(songs.length)}</h2>
      <SpotifyLogo />
      {reasons.map((why, index) => (
        <Fragment key={why}>
          <h3 id={`why-${index}`}>{why}</h3>
          <ul className="rows" aria-labelledby={`why-${index}`}>
            {songs
              .filter((song) => whyLeft(song) === why)
              .map((song) => (
                <li key={song.id}>
                  <Link to={`/needs-you#song-${song.id}`}>
                    <bdi>{song.title}</bdi>
                  </Link>{" "}
                  <bdi>{song.artist}</bdi>
                </li>
              ))}
          </ul>
        </Fragment>
      ))}
    </section>
  );
}
