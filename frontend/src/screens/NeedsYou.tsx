import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router";
import { queries } from "../api/queries";
import { byHandTitle } from "../copy/byHand";
import { lateApproval } from "../copy/limits";
import { needsYouLead, needsYouTitle } from "../copy/needsYou";
import { Notice } from "../ui/Notice";
import { Page } from "../ui/Page";
import { SpotifyLogo } from "../ui/SpotifyLogo";
import { FailedSongs } from "./needs/FailedSongs";
import { ReviewSongs } from "./needs/ReviewSongs";
import { songIn, titleId } from "./needs/SongTitle";
import { useSteadyOrder } from "./needs/useSteadyOrder";
import "./needs/needs.css";

const LISTS = [queries.review, queries.failures, queries.skipped];

export function NeedsYou() {
  const client = useQueryClient();
  const { hash, key } = useLocation();
  const move = useQuery(queries.move);
  const review = useQuery(queries.review);
  const failures = useQuery(queries.failures);
  const byHand = useQuery(queries.byHand); // only for a link, so the page does not wait for it
  const toReview = useSteadyOrder(review.data ?? []);
  const failed = useSteadyOrder(failures.data ?? []);

  /** The song that is open, or null for none. Without an ID it is the first one to review. */
  const [open, setOpen] = useState<Opened>({ id: songIn(hash), link: key });
  /** The song that gets the focus: a new object each time. */
  const [focus, setFocus] = useState<Focused>({ id: songIn(hash) });
  if (open.link !== key) {
    setOpen({ id: songIn(hash), link: key });
    setFocus({ id: songIn(hash) });
  }

  // An older answer may not have the song that a link leads to.
  const areKnown = review.isFetchedAfterMount && failures.isFetchedAfterMount;
  const linked = songIn(hash);
  const isLinkedElsewhere =
    areKnown && linked !== undefined && !has(toReview, linked) && !has(failed, linked);
  const skipped = useQuery({ ...queries.skipped, enabled: isLinkedElsewhere });
  const reopened = (skipped.data ?? []).filter((song) => song.track_id === open.id);

  const error = move.error ?? review.error ?? failures.error ?? skipped.error;
  const isReady =
    move.data !== undefined && areKnown && (!isLinkedElsewhere || skipped.isFetchedAfterMount);
  useEffect(() => {
    if (!isReady || focus.id === undefined) return;
    const title = document.getElementById(titleId(focus.id));
    title?.focus({ preventScroll: true });
    title?.closest("li")?.scrollIntoView({ block: "nearest" }); // all of it, if there is room
  }, [focus, isReady]);

  if (error) {
    return (
      <Page title="The songs can’t be shown">
        <Notice>{error.message}</Notice>
      </Page>
    );
  }
  if (!isReady) return null;

  const isThere = [toReview, failed, reopened].some((list) => has(list, open.id));
  const openId = open.id === null || isThere ? open.id : toReview[0]?.track_id;
  const openSong = (id: number | undefined) => {
    setOpen({ id: id ?? null, link: key });
    setFocus({ id });
  };
  const askAgain = () =>
    Promise.all(LISTS.map(({ queryKey }) => client.invalidateQueries({ queryKey })));
  /** Takes a song from the page at once. An answer that is on its way may still have it. */
  const remove = async (id: number) => {
    await Promise.all(LISTS.map(({ queryKey }) => client.cancelQueries({ queryKey })));
    for (const { queryKey } of LISTS) {
      client.setQueryData<Song[]>(queryKey, (songs) =>
        songs?.filter((song) => song.track_id !== id),
      );
    }
    await askAgain();
  };
  const decidedIn = (list: Song[]) => (id: number) => {
    openSong(nextTo(id, list));
    void remove(id);
  };
  const props = { openId: openId ?? undefined, onOpen: openSong, askAgain };
  const songs = toReview.length + failed.length;
  // The only part of the page needs no second title. Screen readers can still jump to it.
  const part = toReview.length > 0 && failed.length > 0 ? undefined : "unseen";

  return (
    <Page
      title={needsYouTitle(toReview.length, failed.length)}
      lead={needsYouLead(move.data.state, songs > 0)}
    >
      {toReview.length > 0 && (
        <section className="to-review" aria-labelledby="to-review">
          <h2 id="to-review" className={part}>
            To review
          </h2>
          {toReview.some((song) => song.liked) && <p>{lateApproval}</p>}
          <SpotifyLogo />
          <ReviewSongs songs={toReview} onDecided={decidedIn(toReview)} {...props} />
        </section>
      )}
      {failed.length > 0 && (
        <section className="to-review" aria-labelledby="failed">
          <h2 id="failed" className={part}>
            Could not be moved
          </h2>
          <FailedSongs
            songs={failed}
            onDecided={decidedIn(failed)}
            onRetried={(id) => {
              setFocus({ id: nextTo(id, failed) });
              void remove(id);
            }}
            onAllRetried={() => void askAgain()}
            {...props}
          />
        </section>
      )}
      {reopened.length > 0 && (
        <section className="to-review" aria-labelledby="skipped">
          <h2 id="skipped">You skipped this song</h2>
          <SpotifyLogo />
          <ReviewSongs
            songs={reopened}
            canSkip={false}
            onDecided={decidedIn(reopened)}
            {...props}
          />
        </section>
      )}
      {byHand.data?.some((item) => !item.done) && (
        <p className="also">
          <Link to="/by-hand">{byHandTitle(byHand.data)}</Link>
        </p>
      )}
    </Page>
  );
}

interface Song {
  track_id: number;
}

interface Opened {
  id: number | null | undefined;
  /** The visit of the page that this belongs to. A link can lead here again. */
  link: string;
}

interface Focused {
  id: number | undefined;
}

function has(songs: Song[], id: number | null | undefined): boolean {
  return songs.some((song) => song.track_id === id);
}

/** The song after this one or, after the last one, the first that is left. */
function nextTo(id: number, songs: Song[]): number | undefined {
  const after = songs.findIndex((song) => song.track_id === id) + 1;
  return (songs[after] ?? songs.find((song) => song.track_id !== id))?.track_id;
}
