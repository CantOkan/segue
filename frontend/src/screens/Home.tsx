import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { type Move, api } from "../api/client";
import { queries } from "../api/queries";
import { keepPremium, openOnceADay, whyLimit } from "../copy/limits";
import { BoardList } from "../shelf/BoardList";
import { Shelf } from "../shelf/Shelf";
import { useView } from "../shelf/useView";
import { Button } from "../ui/Button";
import { Notice } from "../ui/Notice";
import { Page } from "../ui/Page";
import { SpotifyLogo } from "../ui/SpotifyLogo";
import { useAction } from "../ui/useAction";
import { useSpoken } from "../ui/useSpoken";
import { headingOf } from "./home/heading";
import { SignInAgain } from "./setup/SignInAgain";

/** The main screen while a move is on: what happens now, and the shelf. */
export function Home({ move }: { move: Move }) {
  const client = useQueryClient();
  const shelf = useQuery(queries.shelf);
  const limits = useQuery(queries.limits);
  const isPaused = move.state === "paused";
  const connections = useQuery({ ...queries.connections, enabled: isPaused });
  const { problem, run } = useAction();
  const [view, setView] = useView();
  /** What the server said to the last click. */
  const [answer, setAnswer] = useState<Move>();

  const error = shelf.error ?? limits.error;
  if (error) {
    return (
      <Page title="The shelf can’t be shown">
        <Notice>{error.message}</Notice>
      </Page>
    );
  }
  if (!shelf.data || !limits.data) return null;

  const change = (action: () => Promise<Move>) => () => {
    run(async () => {
      setAnswer(client.setQueryData(queries.move.queryKey, await action()));
    });
  };
  const google = connections.data?.find((one) => one.service === "youtube");
  // Until the connections are known, it is what the pause says. The shelf does not wait for that.
  const isSignedIn =
    google !== undefined && connections.isFetchedAfterMount
      ? google.status === "connected"
      : move.pause_reason !== "signed_out";
  const { boards, limited_by } = shelf.data;
  const { title, lead } = headingOf({
    move,
    shelf: shelf.data,
    isSignedIn,
    nextReset: new Date(limits.data.next_reset),
  });
  const why = whyLimit(limited_by, limits.data);
  const hasDaysToCome = boards.some((board) => board.kind === "planned");

  return (
    <Page title={title} lead={lead}>
      <News title={title} isAnswer={move === answer} />
      {problem !== undefined && <Notice>{problem}</Notice>}
      {isPaused && (
        <div className="decide">
          {isSignedIn ? (
            <Button onClick={change(api.resume)}>Resume</Button>
          ) : (
            <SignInAgain service="youtube" />
          )}
        </div>
      )}
      {view === "shelf" && <Shelf boards={boards} />}
      <div className="under-shelf">
        {hasDaysToCome && (
          <>
            <p>
              <strong>{why.question}</strong> {why.answer}
            </p>
            <p>{openOnceADay}</p>
          </>
        )}
        <p>{keepPremium}</p>
      </div>
      <div className="under-shelf-buttons">
        <Button
          onClick={() => {
            setView(view === "shelf" ? "list" : "shelf");
          }}
        >
          {view === "shelf" ? "Show as a list" : "Show as a shelf"}
        </Button>
        {!isPaused && <Button onClick={change(api.pause)}>Pause</Button>}
      </div>
      {view === "list" && (
        <>
          <SpotifyLogo />
          <BoardList boards={boards} withDays />
        </>
      )}
    </Page>
  );
}

/** Reads out what has changed by itself. The first title is read with the page, and after a click
 * the heading has the focus. */
function News({ title, isAnswer }: { title: string; isAnswer: boolean }) {
  const [known, setKnown] = useState<string | undefined>(title);
  if (isAnswer && title !== known) setKnown(title);
  if (!isAnswer && known !== undefined && title !== known) setKnown(undefined);
  const spoken = useSpoken(title === known ? "" : title);
  return (
    <div className="unseen" role="status">
      {spoken}
    </div>
  );
}
