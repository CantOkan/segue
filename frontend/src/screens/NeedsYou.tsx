import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router";
import { type Decision, api } from "../api/client";
import { queries } from "../api/queries";
import { byHandTitle } from "../copy/byHand";
import { lateApproval } from "../copy/limits";
import { decidedElsewhere, needsYouLead, needsYouTitle } from "../copy/needsYou";
import { Notice } from "../ui/Notice";
import { Page } from "../ui/Page";
import { SpotifyLogo } from "../ui/SpotifyLogo";
import { FailedSongs } from "./needs/FailedSongs";
import { ReviewSongs } from "./needs/ReviewSongs";
import { songIn, titleId } from "./needs/SongTitle";
import { useSent } from "./needs/useSent";
import { useSteadyOrder } from "./needs/useSteadyOrder";
import "./needs/needs.css";

const LISTS = [queries.review, queries.failures, queries.skipped];

export function NeedsYou() {
  const client = useQueryClient();
  const { hash, key } = useLocation();
  const link = `${key}${hash}`; // a hash that is typed into the address has no key of its own
  const move = useQuery(queries.move);
  const review = useQuery(queries.review);
  const failures = useQuery(queries.failures);
  const byHand = useQuery(queries.byHand); // only for a link, so the page does not wait for it
  const toReview = useSteadyOrder(review.data ?? []);
  const failed = useSteadyOrder(failures.data ?? []);

  /** The song that is open, or null for none. Without an ID it is the first one to review. */
  const [open, setOpen] = useState<Opened>({ id: songIn(hash), link });
  /** The song that gets the focus: a new object each time. */
  const [focus, setFocus] = useState<Focused>({ id: songIn(hash) });
  if (open.link !== link) {
    setOpen({ id: songIn(hash), link });
    setFocus({ id: songIn(hash) });
  }

  // An older answer may not have the song that a link leads to.
  const areKnown = review.isFetchedAfterMount && failures.isFetchedAfterMount;
  const linked = songIn(hash);
  /** Whether that song is to be found among the skipped ones. That is decided once for each visit:
   * later it is gone because the user has decided it. */
  const [lookup, setLookup] = useState<{ link: string; isNeeded: boolean }>();
  if (areKnown && lookup?.link !== link) {
    const isNeeded = linked !== undefined && !has(toReview, linked) && !has(failed, linked);
    setLookup({ link, isNeeded });
  }
  const isNeeded = lookup?.link === link && lookup.isNeeded;
  const skipped = useQuery({ ...queries.skipped, enabled: isNeeded });
  const reopened = isNeeded ? (skipped.data ?? []).filter((one) => one.track_id === linked) : [];

  const isReady =
    move.data !== undefined &&
    lookup?.link === link &&
    (!lookup.isNeeded || skipped.isFetchedAfterMount);
  /** What was shown once does not go away again. */
  const [isShown, setIsShown] = useState(false);
  if (isReady && !isShown) setIsShown(true);
  useEffect(() => {
    if (!isReady || focus.id === undefined) return;
    const title = document.getElementById(titleId(focus.id));
    title?.focus({ preventScroll: true });
    title?.closest("li")?.scrollIntoView({ block: "nearest" }); // all of it, if there is room
  }, [focus, isReady]);

  const lists: Song[][] = [toReview, failed, reopened];
  const isThere = (id: number | null | undefined) => lists.some((list) => has(list, id));
  // An event can take a song away before the answer comes. Then the page is already at the next.
  const next =
    open.after === undefined ? toReview[0]?.track_id : (open.after.find(isThere) ?? null);
  const openId = open.id === null || isThere(open.id) ? open.id : next;
  // Then that is the open one, even if the other song comes back because it could not be moved.
  if (isReady && openId !== undefined && openId !== open.id) setOpen({ ...open, id: openId });
  /** What the page shows when an answer comes, maybe long after the click. */
  const shownRef = useRef({ open, isThere });
  useEffect(() => {
    shownRef.current = { open, isThere };
  });

  const askAgain = () =>
    Promise.all(
      [...LISTS, queries.move].map(({ queryKey }) => client.invalidateQueries({ queryKey })),
    );
  const { sent, send, forget } = useSent(askAgain);

  const error = move.error ?? review.error ?? failures.error ?? skipped.error;
  if (error) {
    return (
      <Page title="The songs can’t be shown">
        <Notice>{error.message}</Notice>
      </Page>
    );
  }
  if (!isShown || move.data === undefined) return null;

  const openSong = (id: number) => {
    setOpen({ id, link });
    setFocus({ id });
  };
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
  /** The songs that come after this one, as the page stands now: those below it, then the first
   * ones. */
  const songsAfter = (id: number) => {
    const songs = (lists.find((list) => has(list, id)) ?? []).map((song) => song.track_id);
    const place = songs.indexOf(id);
    return [...songs.slice(place + 1), ...songs.slice(0, place)];
  };
  /** The next song takes the place of this one, if the user has not gone to another one.
   *
   * `after`: what `songsAfter` said at the click. */
  const leave = (id: number, after: number[], { opensNext }: { opensNext: boolean }) => {
    const shown = shownRef.current;
    const next = after.find(shown.isThere);
    const wasOpen = shown.open.id === id;
    const row = document.getElementById(titleId(id))?.closest("li");
    const hasFocus = row?.contains(document.activeElement) ?? false;
    const focused = document.activeElement;
    // If the row went first, the heading of the page has caught the focus.
    const isFocusNowhere = focused === document.body || (!row && focused?.id === "content");
    if (opensNext && wasOpen) setOpen((now) => ({ ...now, id: next ?? null, after }));
    if (hasFocus || ((wasOpen || !row) && isFocusNowhere)) setFocus({ id: next });
    void remove(id);
  };
  const isIn =
    ({ queryKey }: (typeof LISTS)[number], id: number) =>
    () =>
      has(client.getQueryData<Song[]>(queryKey) ?? [], id);
  const decide = (place: (typeof LISTS)[number], song: Named, what: Decision) => {
    const id = song.track_id;
    const after = songsAfter(id);
    if (openId === id) setOpen({ id, link, after });
    send({
      song,
      link: "link" in what ? what.link : undefined,
      ask: () => api.decide(id, what),
      onDone: () => {
        leave(id, after, { opensNext: true });
      },
      isStillThere: isIn(place, id),
    });
  };
  const retry = (song: Named) => {
    const id = song.track_id;
    const after = songsAfter(id);
    send({
      song,
      ask: () => api.retry([id]),
      onDone: () => {
        leave(id, after, { opensNext: false });
      },
      isStillThere: isIn(queries.failures, id),
    });
  };
  const props = { openId: openId ?? undefined, sent, onOpen: openSong };
  const gone = [...sent].filter(([, one]) => one.isGone);
  const { state, cleaned_up: isOver } = move.data;
  const songs = toReview.length + failed.length;
  // The only part of the page needs no second title. Screen readers can still jump to it.
  const part = toReview.length > 0 && failed.length > 0 ? undefined : "unseen";

  return (
    <Page
      title={needsYouTitle(toReview.length, failed.length)}
      lead={needsYouLead(state, songs > 0)}
    >
      {gone.length > 0 && (
        <div className="needs-you gone">
          {gone.map(([id, { title, problem }]) => (
            <Notice key={id}>{isOver ? problem : decidedElsewhere(title)}</Notice>
          ))}
        </div>
      )}
      {toReview.length > 0 && (
        <section className="needs-you" aria-labelledby="to-review">
          <h2 id="to-review" className={part}>
            To review
          </h2>
          {toReview.some((song) => song.liked) && <p>{lateApproval}</p>}
          <SpotifyLogo />
          <ReviewSongs
            songs={toReview}
            onDecide={(song, what) => {
              decide(queries.review, song, what);
            }}
            {...props}
          />
        </section>
      )}
      {failed.length > 0 && (
        <section className="needs-you" aria-labelledby="failed">
          <h2 id="failed" className={part}>
            Could not be moved
          </h2>
          <FailedSongs
            songs={failed}
            onDecide={(song, what) => {
              decide(queries.failures, song, what);
            }}
            onRetry={retry}
            askAgain={askAgain}
            onAllRetried={forget}
            {...props}
          />
        </section>
      )}
      {reopened.length > 0 && (
        <section className="needs-you" aria-labelledby="skipped">
          <h2 id="skipped">You skipped this song</h2>
          <SpotifyLogo />
          <ReviewSongs
            songs={reopened}
            canSkip={false}
            onDecide={(song, what) => {
              decide(queries.skipped, song, what);
            }}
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

interface Named extends Song {
  title: string;
}

interface Opened {
  id: number | null | undefined;
  /** What comes after it, once the user has decided about it. */
  after?: number[];
  /** The visit of the page that this belongs to. A link can lead here again. */
  link: string;
}

interface Focused {
  id: number | undefined;
}

function has(songs: Song[], id: number | null | undefined): boolean {
  return songs.some((song) => song.track_id === id);
}
