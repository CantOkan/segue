import { useState } from "react";
import { type Decision, type FailedSong, api } from "../../api/client";
import { leftOut } from "../../copy/needsYou";
import { playingTime } from "../../copy/songs";
import { Button } from "../../ui/Button";
import { Notice } from "../../ui/Notice";
import { SpotifyLogo } from "../../ui/SpotifyLogo";
import { useAction } from "../../ui/useAction";
import { Choice } from "./Choice";
import { Refusal } from "./Refusal";
import { SongTitle, titleId } from "./SongTitle";
import type { Sent } from "./useSent";

interface Actions {
  onOpen: (id: number) => void;
  onDecide: (song: FailedSong, what: Decision) => void;
  onRetry: (song: FailedSong) => void;
}

interface Props extends Actions {
  songs: FailedSong[];
  openId: number | undefined;
  sent: ReadonlyMap<number, Sent>;
  /** Asks again for the songs of the page. */
  askAgain: () => Promise<unknown>;
  onAllRetried: (songs: number[]) => void;
}

/** Whether the cause lies in the video, so that another one helps. */
export function needsAnotherVideo({ reasons }: Pick<FailedSong, "reasons">): boolean {
  return reasons.some(({ kind }) => kind === "video_removed" || kind === "rating_disabled");
}

export function FailedSongs({ songs, openId, sent, askAgain, onAllRetried, ...actions }: Props) {
  const { problem, run } = useAction();
  const [notAsked, setNotAsked] = useState(0);
  // Where likes are turned off, nothing changes by itself.
  const canRetry = songs.filter((song) =>
    song.reasons.some(({ kind }) => kind !== "rating_disabled"),
  );
  const isRemoved = (song: FailedSong) => song.reasons.some(({ kind }) => kind === "video_removed");
  const removed = canRetry.filter(isRemoved).length;
  // Only those can be left out. The user can have done something about them since then.
  const stillLeftOut = Math.min(notAsked, removed);
  const retryAll = () => {
    run(
      async () => {
        setNotAsked(0);
        const { left_out } = await api.retry([]);
        // The server does not say which ones were left out, only that they are among these.
        const retried = canRetry.filter((song) => left_out === 0 || !isRemoved(song));
        onAllRetried(retried.map((song) => song.track_id));
        await askAgain();
        setNotAsked(left_out);
      },
      { askAgain },
    );
  };

  return (
    <>
      {canRetry.length > 1 && (
        <div className="retry-all">
          <Button onClick={retryAll}>Retry all</Button>
          {removed > 0 && <p>Segue searches again for songs whose video was removed.</p>}
        </div>
      )}
      {problem !== undefined && <Notice>{problem}</Notice>}
      {stillLeftOut > 0 && <Notice>{leftOut(stillLeftOut)}</Notice>}
      <SpotifyLogo />
      <ul className="rows needs">
        {songs.map((song) => (
          <Failed
            key={song.track_id}
            song={song}
            isOpen={song.track_id === openId && needsAnotherVideo(song)}
            sent={sent.get(song.track_id)}
            {...actions}
          />
        ))}
      </ul>
    </>
  );
}

interface FailedProps extends Actions {
  song: FailedSong;
  isOpen: boolean;
  sent: Sent | undefined;
}

function Failed({ song, isOpen, sent, onOpen, onDecide, onRetry }: FailedProps) {
  const id = song.track_id;
  const reasons = song.reasons.map(({ text }) => <p key={text}>{text}</p>);
  if (isOpen) {
    return (
      <li className="failed open">
        <div className="song">
          <SongTitle song={song} />
          <span className="time">{playingTime(song.duration_s)}</span>
        </div>
        {reasons}
        <Choice
          song={song}
          titleId={titleId(id)}
          canSkip
          nothingFound="Segue found no other video for this song."
          sent={sent}
          onDecide={(what) => {
            onDecide(song, what);
          }}
        />
      </li>
    );
  }
  return (
    <li className="failed">
      <div className="who">
        <SongTitle song={song} />
      </div>
      <div className="why">{reasons}</div>
      {needsAnotherVideo(song) ? (
        <Button
          onClick={() => {
            onOpen(id);
          }}
        >
          Choose another match <span className="unseen">for {song.title}</span>
        </Button>
      ) : (
        <Button
          onClick={() => {
            onRetry(song);
          }}
        >
          Retry <span className="unseen">{song.title}</span>
        </Button>
      )}
      <Refusal sent={sent} />
    </li>
  );
}
