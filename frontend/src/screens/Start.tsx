import { type QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, Navigate } from "react-router";
import { type Plan, api } from "../api/client";
import { queries } from "../api/queries";
import { whenSaved } from "../api/saving";
import {
  changesDuringTheMove,
  consent,
  dailyWrites,
  noBulkUndo,
  openOnceADay,
  sharedLikes,
} from "../copy/limits";
import { lengthOf } from "../copy/move";
import { Button } from "../ui/Button";
import { Notice } from "../ui/Notice";
import { Page } from "../ui/Page";
import { useAction } from "../ui/useAction";
import { requestFor, startingChoice } from "./choose/choice";
import { AccessEnded } from "./setup/SignInAgain";
import "./start/start.css";

export function Start() {
  const client = useQueryClient();
  const move = useQuery(queries.move);
  const isReady = move.data?.state === "ready";
  const plan = useQuery({ ...savedPlan, enabled: isReady });
  const limits = useQuery({ ...queries.limits, enabled: isReady });
  const connections = useQuery({ ...queries.connections, enabled: isReady });
  const { problem, run } = useAction();

  if (move.data && !isReady) return <Navigate to="/" replace />;
  const error = move.error ?? plan.error ?? limits.error ?? connections.error;
  if (error) {
    return (
      <Page title="The move can’t start yet">
        <Notice>{error.message}</Notice>
        <Link to="/choose">Change what to move</Link>
      </Page>
    );
  }
  if (!move.data || !plan.data || !limits.data || !connections.data) return null;

  const hasSongs = plan.data.songs > 0;
  const hasGoogle = connections.data.some(
    (one) => one.service === "youtube" && one.status === "connected",
  );
  const { version } = plan.data;
  const start = () => {
    run(
      async () => {
        client.setQueryData(queries.move.queryKey, await api.start({ version }));
      },
      { askAgain: plan.refetch },
    );
  };
  return (
    <Page
      title={hasSongs ? "Read this before you start" : "Only the final check is left"}
      lead={lengthOf(plan.data, limits.data)}
    >
      <ul className="rows facts">
        {factsAbout(plan.data, limits.data.writes_per_day).map((fact) => (
          <li key={fact}>{fact}</li>
        ))}
      </ul>
      <div className="decide">
        {hasGoogle ? (
          <>
            {problem !== undefined && <Notice>{problem}</Notice>}
            <Button kind="main" onClick={start}>
              {hasSongs
                ? consent(plan.data, move.data.account_name ?? "YouTube")
                : "Start the final check"}
            </Button>
          </>
        ) : (
          <AccessEnded service="youtube" />
        )}
        <Link className="button text" to="/choose">
          Change what to move
        </Link>
      </div>
    </Page>
  );
}

/** The plan for the choice that the server has saved, worked out anew on every visit. */
const savedPlan = {
  queryKey: ["saved-plan"],
  queryFn: async ({ client }: { client: QueryClient }) => {
    await whenSaved(client);
    const library = await api.library();
    return api.plan(requestFor(library.lists, startingChoice(library)));
  },
  gcTime: 0, // the numbers on the button are never those of an earlier choice
};

/** What to know before the start, the most important last: it stands above the button. */
function factsAbout(plan: Plan, writesPerDay: number): string[] {
  if (plan.songs === 0) return [FINAL_CHECK];
  const takesDays = plan.days > 1;
  return [
    // If the writes are the limit, the length has said so.
    takesDays && plan.limited_by !== "writes" && dailyWrites(writesPerDay),
    takesDays && openOnceADay,
    changesDuringTheMove,
    plan.likes > 0 && sharedLikes,
    noBulkUndo,
  ].filter((fact) => fact !== false);
}

const FINAL_CHECK =
  "The final check reads your Spotify library once more. Songs you have added there since are moved too.";
