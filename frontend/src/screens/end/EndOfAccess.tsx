import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { type Move, api } from "../../api/client";
import { queries } from "../../api/queries";
import { number } from "../../copy/words";
import { Button } from "../../ui/Button";
import { Dialog } from "../../ui/Dialog";
import { LibraryDownload } from "../../ui/LibraryDownload";
import { Notice } from "../../ui/Notice";
import { OutsideLink } from "../../ui/OutsideLink";
import { useAction } from "../../ui/useAction";
import "./end.css";

const REMOVE = "Remove access and data";
const GOOGLE_PAGE = "https://security.google.com/settings/security/permissions";
/** Nothing can be removed while songs are moving. The test has no button to pause it. */
const FIRST: Partial<Record<Move["state"], string>> = {
  testing: "Wait until the test is over.",
  running: "Pause the move first.",
  checking: "Pause the move first.",
};

interface Props {
  move: Move;
  /** Whether it is the next thing to do. */
  isNext?: boolean;
}

/** The end of Segue's access to both accounts, and how it went. */
export function EndOfAccess({ move, isNext = false }: Props) {
  const heading = useRef<HTMLHeadingElement>(null);
  const [isAsking, setIsAsking] = useState(false);
  const isRemoved = move.cleaned_up;

  // The button that opened the question is gone, and here is the answer.
  useEffect(() => {
    if (isRemoved && isAsking) heading.current?.focus();
  }, [isRemoved, isAsking]);

  if (isRemoved) {
    return (
      <section className="part end">
        <h2 ref={heading} tabIndex={-1}>
          {outcomeOf(move)}
        </h2>
        <Outcome move={move} />
      </section>
    );
  }
  const first = FIRST[move.state];
  return (
    <section className="part end">
      <h2>End Segue’s access</h2>
      <p>
        YouTube’s rules allow apps to keep its data for 30 days at most. So when you are done, let
        Segue delete it and sign out. Your songs on YouTube Music stay.
      </p>
      <div className="decide">
        {first !== undefined && <p>{first}</p>}
        <Button
          kind={isNext ? "main" : "plain"}
          isWaiting={first !== undefined}
          onClick={() => {
            setIsAsking(true);
          }}
        >
          {REMOVE}
        </Button>
      </div>
      {isAsking && (
        <Question
          move={move}
          onClose={() => {
            setIsAsking(false);
          }}
        />
      )}
    </section>
  );
}

function Question({ move, onClose }: { move: Move; onClose: () => void }) {
  const client = useQueryClient();
  const keep = useRef<HTMLButtonElement>(null);
  const shelf = useQuery(queries.shelf);
  const { problem, run } = useAction();
  const [isRemoving, setIsRemoving] = useState(false);

  const remove = () => {
    run(
      async () => {
        setIsRemoving(true);
        try {
          await api.finish();
          await client.invalidateQueries(); // nothing is as it was
        } finally {
          setIsRemoving(false);
        }
      },
      { askAgain: () => client.invalidateQueries({ queryKey: queries.move.queryKey }) },
    );
  };

  const left = shelf.data === undefined ? 0 : shelf.data.total - shelf.data.moved;
  return (
    <Dialog
      title={`${REMOVE}?`}
      firstFocus={keep}
      onClose={onClose}
      text={
        <>
          <p>
            This ends the move for good: after it, Segue can’t add or check anything.
            {left > 0 && ` ${goToByHand(left)}`}
          </p>
          {move.state !== "finished" && (
            <p>To start another move later, Segue needs a new data folder.</p>
          )}
          <p>
            <strong>Deleted:</strong> your sign-ins, the client IDs and the client secret, and
            everything that came from YouTube, such as which video belongs to which song.
          </p>
          <p>
            <strong>Kept:</strong> your list of songs from Spotify, the list of what to add
            yourself, and the download of your library. What is on YouTube Music stays there.
          </p>
        </>
      }
    >
      {problem !== undefined && <Notice>{problem}</Notice>}
      <div className="decide">
        <Button kind="main" isWaiting={isRemoving} onClick={remove}>
          {isRemoving ? "Removing access and data" : REMOVE}
        </Button>
        <Button ref={keep} onClick={onClose}>
          Keep them
        </Button>
      </div>
    </Dialog>
  );
}

/** What becomes of the songs that are not moved. */
function goToByHand(songs: number): string {
  const which =
    songs === 1 ? "The song that is left goes" : `The ${number(songs)} songs that are left go`;
  return `${which} onto your list of what to add yourself.`;
}

function outcomeOf({ report, restart_needed }: Move): string {
  if (restart_needed) return "Restart Segue to finish deleting.";
  if (report?.access_revoked === false) return "Google hasn’t confirmed that the access is over";
  return "Access and data are removed";
}

function Outcome({ move: { report, restart_needed } }: { move: Move }) {
  const answer = report?.access_revoked ?? null;
  return (
    <>
      {restart_needed && (
        <p>The data is deleted, but parts of it stay in Segue’s file until the next start.</p>
      )}
      {answer === true && <p>Google has confirmed that Segue has no access any more.</p>}
      {answer === false && (
        <p>
          {restart_needed && "Google hasn’t confirmed that Segue’s access is over. "}
          Segue has deleted its sign-in. To be sure, remove Segue at Google too, on the page with{" "}
          <OutsideLink href={GOOGLE_PAGE}>your account’s connections</OutsideLink>.
        </p>
      )}
      {answer === null && <p>Segue had no access to Google that it could end.</p>}
      <p>
        Your list of songs is still here. <LibraryDownload />
      </p>
    </>
  );
}
