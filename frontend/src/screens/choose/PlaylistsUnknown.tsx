import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { queries } from "../../api/queries";
import { Button } from "../../ui/Button";
import { AccessEnded } from "../setup/SignInAgain";

/** For so long the server repeats that YouTube did not answer, without asking it again. */
const MINUTE = 60_000;

/** Without an answer from YouTube, no list can be added to a playlist that is there already. */
export function PlaylistsUnknown() {
  const { data: connections } = useQuery(queries.connections);
  const library = useQuery({ ...queries.library, refetchOnMount: false }); // the page has asked
  const { dataUpdatedAt: answeredAt, isFetching } = library;
  /** The answer that a minute has passed since. */
  const [waitedSince, setWaitedSince] = useState<number>();

  useEffect(() => {
    const wait = answeredAt + MINUTE - Date.now();
    const timer = setTimeout(() => {
      setWaitedSince(answeredAt);
    }, wait);
    return () => {
      clearTimeout(timer);
    };
  }, [answeredAt]);

  const isTooEarly = waitedSince !== answeredAt;
  const isSignedOut = connections?.some(
    (one) => one.service === "youtube" && one.status !== "connected",
  );
  return (
    <div className="problem">
      {isSignedOut ? (
        <AccessEnded service="youtube" />
      ) : (
        <>
          <p>
            YouTube didn’t say which playlists you already have. Until it does, Segue can only make
            new ones.
          </p>
          <Button isWaiting={isFetching || isTooEarly} onClick={() => void library.refetch()}>
            {isFetching ? "Asking YouTube" : isTooEarly ? "Ask again in a minute" : "Ask again"}
          </Button>
        </>
      )}
    </div>
  );
}
