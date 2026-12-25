import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, Navigate } from "react-router";
import { type Connection, type Move, type Service, api } from "../api/client";
import { queries } from "../api/queries";
import { waiting } from "../copy/limits";
import { noConnection } from "../copy/move";
import { count } from "../copy/words";
import { Button } from "../ui/Button";
import { Notice } from "../ui/Notice";
import { Page } from "../ui/Page";
import { useAction } from "../ui/useAction";
import { SignInAgain } from "./setup/SignInAgain";
import { AfterNo } from "./test/AfterNo";
import { Before } from "./test/Before";
import { TestSongs } from "./test/TestSongs";
import { headingOf, songsOf, viewOf } from "./test/view";
import "./setup/setup.css";
import "./test/test.css";

export function Test() {
  const client = useQueryClient();
  const move = useQuery(queries.move);
  const isOver = move.data !== undefined && !isTestTime(move.data);
  const enabled = move.data !== undefined && !isOver;
  const songTest = useQuery({ ...queries.songTest(move.data?.state ?? "choosing"), enabled });
  const shelf = useQuery({ ...queries.shelf, enabled });
  const connections = useQuery({ ...queries.connections, enabled });
  const limits = useQuery({ ...queries.limits, enabled });
  // Only for one sentence, and YouTube may be slow to answer: the page does not wait for it.
  const library = useQuery({ ...queries.library, enabled });
  const { problem, run } = useAction();
  /** Set after the answer "No", until the next test. After a reload the page starts over. */
  const [saidNo, setSaidNo] = useState<{ wereLikes: boolean }>();

  if (isOver) return <Navigate to="/" replace />;
  const error = move.error ?? songTest.error ?? shelf.error ?? connections.error ?? limits.error;
  if (error) {
    return (
      <Page title="The test can’t be shown">
        <Notice>{error.message}</Notice>
      </Page>
    );
  }
  const isShelfNew = shelf.isFetchedAfterMount; // an older one can be that of another choice
  if (!move.data || !songTest.data || !shelf.data || !isShelfNew) return null;
  if (!connections.data || !limits.data) return null;

  const show = (next: Move) => {
    client.setQueryData(queries.move.queryKey, next);
  };
  const { version } = songTest.data;
  const startTest = () => {
    run(
      async () => {
        show(await api.startTest({ version }));
        setSaidNo(undefined);
      },
      { askAgain: () => Promise.all([songTest.refetch(), shelf.refetch(), library.refetch()]) },
    );
  };
  const resume = () => {
    run(async () => {
      show(await api.resume());
    });
  };
  const answer = (appeared: boolean) => {
    run(async () => {
      show(await api.answerTest(appeared));
    });
  };
  const sayNo = (wereLikes: boolean) => {
    setSaidNo({ wereLikes }); // now, because the server may tell first that the state has changed
    run(async () => {
      try {
        show(await api.answerTest(false));
      } catch (refusal) {
        setSaidNo(undefined);
        throw refusal;
      }
    });
  };

  const view = viewOf(songTest.data, shelf.data, saidNo !== undefined);
  const hasPlaylists =
    library.data?.lists.some((one) => one.kind === "playlist" && one.selected) ?? true;
  const songs = songsOf(view, songTest.data, shelf.data);
  const songsWaiting = songs.filter((one) => one.status === "waiting").length;
  const unsure = songs.filter((one) => one.status === "review").length;
  const hasOthers = shelf.data.boards.some((board) =>
    board.songs.some((one) => one.status === "waiting"),
  );
  const signedOut = lostAccess(connections.data);
  const wereLikes = saidNo?.wereLikes ?? false;
  const heading = headingOf(view, {
    songTest: songTest.data,
    move: move.data,
    wereLikes,
    isSignedIn: signedOut !== "youtube",
  });
  // The move got here by itself. After a click the heading has the focus and is read anyway.
  const isNews = view === "question" || view === "nothing added" || view === "paused";

  return (
    <Page {...heading}>
      <div className="unseen" role="status">
        {isNews && heading.title}
      </div>
      {view === "nothing chosen" && (
        <div className="decide">
          <Link className="button main" to="/choose">
            Choose what to move
          </Link>
        </div>
      )}
      {view === "nothing left" && (
        <div className="decide">
          {problem !== undefined && <Notice>{problem}</Notice>}
          <Button kind="main" onClick={startTest}>
            Check what arrived
          </Button>
          <Link className="button text" to="/choose">
            Change what to move
          </Link>
        </div>
      )}
      {view === "before" && (
        <Before
          songTest={songTest.data}
          songs={songs}
          hasPlaylists={hasPlaylists}
          signedOut={signedOut}
          problem={problem}
          onStart={startTest}
        />
      )}
      {view === "after no" && (
        <AfterNo
          account={move.data.account_name ?? "the one you signed in with"}
          wereLikes={wereLikes}
          songTest={songTest.data}
          hasPlaylists={hasPlaylists}
          signedOut={signedOut}
          problem={problem}
          onStart={startTest}
        />
      )}
      {view === "paused" && (
        <div className="decide">
          {signedOut === "youtube" ? (
            <SignInAgain service={signedOut} />
          ) : (
            <>
              {problem !== undefined && <Notice>{problem}</Notice>}
              <Button kind="main" onClick={resume}>
                Resume
              </Button>
            </>
          )}
        </div>
      )}
      {(view === "testing" || view === "paused" || view === "nothing added") && (
        <TestSongs songs={songs} withStates />
      )}
      {view === "testing" && unsure > 0 && (
        <p>
          Segue isn’t sure which video is right for {count(unsure, "song")}, so it takes{" "}
          {unsure === 1 ? "another one" : "others"} instead.
        </p>
      )}
      {view === "testing" && move.data.waiting_for === "tomorrow" && (
        <p>{waiting(new Date(limits.data.next_reset), songsWaiting)}</p>
      )}
      {view === "testing" && move.data.waiting_for === "youtube" && (
        <p>YouTube asked Segue to slow down. It goes on by itself in a few minutes.</p>
      )}
      {view === "testing" && move.data.waiting_for === "connection" && <p>{noConnection}</p>}
      {view === "question" && (
        <>
          <TestSongs songs={songs} />
          <div className="decide">
            {problem !== undefined && <Notice>{problem}</Notice>}
            <Button
              onClick={() => {
                answer(true);
              }}
            >
              Yes, they’re there
            </Button>
            <Button
              onClick={() => {
                sayNo(songTest.data.places.some((place) => place.kind === "liked"));
              }}
            >
              No
            </Button>
          </div>
        </>
      )}
      {view === "nothing added" && (
        <div className="decide">
          {problem !== undefined && <Notice>{problem}</Notice>}
          <Button
            kind="main"
            onClick={() => {
              answer(!hasOthers); // without other songs there is nothing to test
            }}
          >
            {hasOthers ? "Test with other songs" : "Continue"}
          </Button>
        </div>
      )}
    </Page>
  );
}

/** Whether the 5-song test comes next or is on. */
function isTestTime({ state, test_passed }: Move): boolean {
  return (
    ["choosing", "testing", "test_check"].includes(state) || (state === "paused" && !test_passed)
  );
}

/** The service to sign in to again. The test needs both; Google first, because it writes there. */
function lostAccess(connections: Connection[]): Service | undefined {
  const services = connections
    .filter((one) => one.status !== "connected")
    .map((one) => one.service);
  return services.includes("youtube") ? "youtube" : services[0];
}
