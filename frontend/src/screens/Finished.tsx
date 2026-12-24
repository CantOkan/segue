import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment } from "react";
import { Link, Navigate } from "react-router";
import { type Move, type Shelf, type ShelfSong, api } from "../api/client";
import { queries } from "../api/queries";
import { byHandTitle } from "../copy/byHand";
import { Button } from "../ui/Button";
import { Notice } from "../ui/Notice";
import { Page } from "../ui/Page";
import { SpotifyLogo } from "../ui/SpotifyLogo";
import { useAction } from "../ui/useAction";
import { EndOfAccess } from "./end/EndOfAccess";
import { type Result, canCancelSpotify, reasonsToKeepSpotify, resultOf } from "./finished/result";
import {
  alsoSkipped,
  checkText,
  checkingAdds,
  finishedTitle,
  leftTitle,
  newSongsNeedACheck,
  onlySkipped,
  reasonText,
  whyLeft,
} from "./finished/sentences";
import { AccessEnded } from "./setup/SignInAgain";
import "./finished/finished.css";

/** What has become of the move, and whether Spotify can go. */
export function Finished() {
  const move = useQuery(queries.move);
  const isFinished = move.data?.state === "finished";
  const shelf = useQuery({ ...queries.shelf, enabled: isFinished });
  const byHand = useQuery({ ...queries.byHand, enabled: isFinished }); // only for a link

  if (move.data && !isFinished) return <Navigate to="/" replace />;
  const error = move.error ?? shelf.error;
  if (error) {
    return (
      <Page title="The result can’t be shown">
        <Notice>{error.message}</Notice>
      </Page>
    );
  }
  // Older answers can say that all is well when it is not any more.
  if (!move.isFetchedAfterMount || !shelf.isFetchedAfterMount) return null;
  if (!move.data || !shelf.data) return null;

  const { report, finished_at: when, cleaned_up } = move.data;
  const result = resultOf(move.data, shelf.data);
  return (
    <Page title={finishedTitle(result)} lead={checkText({ result, report, when })}>
      <Verdict move={move.data} result={result} />
      {!cleaned_up && <SongsLeft shelf={shelf.data} />}
      {byHand.data?.some((item) => !item.done) && (
        <p className="also">
          <Link to="/by-hand">{byHandTitle(byHand.data)}</Link>
        </p>
      )}
      <EndOfAccess move={move.data} isNext={canCancelSpotify(result)} />
    </Page>
  );
}

/** The sentence that all of this was for, or what speaks against it. */
function Verdict({ move, result }: { move: Move; result: Result }) {
  const reasons = reasonsToKeepSpotify(result);
  return (
    <section className="part">
      {canCancelSpotify(result) ? (
        <>
          <h2>You can cancel Spotify Premium now.</h2>
          {result.skipped > 0 && <p>{onlySkipped(result.skipped)}</p>}
        </>
      ) : (
        <>
          <h2>Keep Spotify Premium for now:</h2>
          <ul className="reasons">
            {reasons.map((reason) => (
              <li key={reason.kind}>{reasonText(reason)}</li>
            ))}
          </ul>
          {move.cleaned_up && result.skipped > 0 && <p>{alsoSkipped(result.skipped)}</p>}
        </>
      )}
      {!move.cleaned_up && <NextSteps result={result} />}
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
    <section className="left" aria-labelledby="left">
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
