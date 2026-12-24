import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router";
import { type Library, exportAddress } from "../../api/client";
import { queries } from "../../api/queries";
import { byHand } from "../../copy/move";
import { Button } from "../../ui/Button";
import { Notice } from "../../ui/Notice";
import { SpotifyLogo } from "../../ui/SpotifyLogo";
import { AccessEnded } from "../setup/SignInAgain";
import { Country } from "./Country";
import { Estimate } from "./Estimate";
import { FirstSongs } from "./FirstSongs";
import { ListRow } from "./ListRow";
import {
  type Choice,
  hasSameName,
  idsOf,
  inOrder,
  modeOf,
  requestFor,
  startingChoice,
} from "./choice";
import { usePlan } from "./usePlan";

interface Props {
  library: Library;
  /** The lists there were before the library was read again. */
  known: ReadonlySet<number> | undefined;
  /** After it nothing is left to do but to start. */
  isTested: boolean;
  onReadAgain: () => Promise<void>;
}

export function Choices({ library, known, isTested, onReadAgain }: Props) {
  const [choice, setChoice] = useState(() => startingChoice(library, known));
  const lists = useMemo(() => inOrder(library.lists), [library.lists]);
  const request = useMemo(() => requestFor(lists, choice), [lists, choice]);
  const { plan, problem, settled } = usePlan(request);
  const { data: limits } = useQuery(queries.limits);
  const { data: items } = useQuery(queries.byHand);
  const navigate = useNavigate();

  const change = (changes: Partial<Choice>) => {
    setChoice((before) => ({ ...before, ...changes }));
  };
  const ticked = lists.filter((one) => choice.ticked.has(one.id));
  const playlists = ticked.filter((one) => one.kind === "playlist");

  async function goOn() {
    if (await settled()) void navigate(isTested ? "/start" : "/test");
  }

  async function readAgain() {
    if (await settled()) await onReadAgain(); // the choice has to be there afterwards
  }

  const readAgainButton = !isTested && (
    <Button kind={library.problem === null ? "text" : "plain"} onClick={() => void readAgain()}>
      Read my Spotify library again
    </Button>
  );

  return (
    <>
      {library.problem !== null && (
        <div className="problem">
          <Notice>{library.problem}</Notice>
          {readAgainButton}
        </div>
      )}
      {lists.some((one) => one.same_name === null) && <PlaylistsUnknown />}
      <SpotifyLogo />
      <ul className="rows lists" aria-label="Your Spotify library">
        {lists.map((one) => (
          <ListRow
            key={one.id}
            list={one}
            isTicked={choice.ticked.has(one.id)}
            mode={hasSameName(one, choice) ? modeOf(one, choice) : undefined}
            listSize={limits?.list_size}
            onTick={(isTicked) => {
              const others = ticked.filter((other) => other !== one);
              change({ ticked: idsOf(isTicked ? [...others, one] : others) });
            }}
            onMode={(mode) => {
              change({ modes: new Map(choice.modes).set(one.id, mode) });
            }}
          />
        ))}
      </ul>
      <div className="about-library">
        {items && <p>{byHand(items)}</p>}
        <p>
          Keep a copy before you cancel Spotify.{" "}
          <a href={exportAddress("json")}>Download your library as JSON</a> or{" "}
          <a href={exportAddress("csv")}>
            <span className="unseen">Download your library </span>as CSV
          </a>
          .
        </p>
        {library.problem === null && readAgainButton}
      </div>
      {ticked.length > 1 && (
        <div className="part">
          <FirstSongs
            playlists={playlists}
            areLikesMoved={playlists.length < ticked.length}
            first={choice.first}
            onChange={(first) => {
              change({ first });
            }}
          />
        </div>
      )}
      <div className="part">
        <Country
          country={choice.country}
          onChange={(country) => {
            change({ country });
          }}
        />
      </div>
      <Estimate
        plan={plan}
        limits={limits}
        missing={
          ticked.length === 0
            ? "Choose at least one list."
            : ticked.every((one) => one.songs === 0)
              ? "There are no songs in what you ticked."
              : undefined
        }
        problem={problem}
        next={isTested ? "Continue" : "Test with 5 songs"}
        onNext={() => void goOn()}
      />
    </>
  );
}

/** Without an answer from YouTube, no list can be added to a playlist that is there already. */
function PlaylistsUnknown() {
  const client = useQueryClient();
  const { data: connections } = useQuery(queries.connections);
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
          <Button onClick={() => void client.invalidateQueries(queries.library)}>Ask again</Button>
        </>
      )}
    </div>
  );
}
