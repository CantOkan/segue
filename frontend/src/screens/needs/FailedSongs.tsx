import { type FailedSong, api } from "../../api/client";
import { playingTime } from "../../copy/songs";
import { Button } from "../../ui/Button";
import { Notice } from "../../ui/Notice";
import { SpotifyLogo } from "../../ui/SpotifyLogo";
import { useAction } from "../../ui/useAction";
import { Choice } from "./Choice";
import { SongTitle, titleId } from "./SongTitle";

interface Actions {
  onOpen: (id: number) => void;
  askAgain: () => Promise<unknown>;
  onDecided: (id: number) => void;
  onRetried: (id: number) => void;
}

interface Props extends Actions {
  songs: FailedSong[];
  openId: number | undefined;
  onAllRetried: () => void;
}

/** Whether the cause lies in the video, so that another one helps. */
export function needsAnotherVideo({ reasons }: Pick<FailedSong, "reasons">): boolean {
  return reasons.some(({ kind }) => kind === "video_removed" || kind === "rating_disabled");
}

export function FailedSongs({ songs, openId, onAllRetried, ...actions }: Props) {
  const { problem, run } = useAction();
  // Where likes are turned off, nothing changes by itself.
  const canRetry = songs.filter((song) =>
    song.reasons.some(({ kind }) => kind !== "rating_disabled"),
  );
  const isSearching = canRetry.some((song) =>
    song.reasons.some(({ kind }) => kind === "video_removed"),
  );
  const retryAll = () => {
    run(
      async () => {
        await api.retry([]);
        onAllRetried();
      },
      { askAgain: actions.askAgain },
    );
  };

  return (
    <>
      {canRetry.length > 1 && (
        <div className="retry-all">
          <Button onClick={retryAll}>Retry all</Button>
          {isSearching && <p>Segue searches again for songs whose video was removed.</p>}
        </div>
      )}
      {problem !== undefined && <Notice>{problem}</Notice>}
      <SpotifyLogo />
      <ul className="rows needs">
        {songs.map((song) => (
          <Failed
            key={song.track_id}
            song={song}
            isOpen={song.track_id === openId && needsAnotherVideo(song)}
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
}

function Failed({ song, isOpen, onOpen, askAgain, onDecided, onRetried }: FailedProps) {
  const id = song.track_id;
  const { problem, run } = useAction();
  const retry = () => {
    run(
      async () => {
        await api.retry([id]);
        onRetried(id);
      },
      { askAgain },
    );
  };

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
          askAgain={askAgain}
          onDecided={() => {
            onDecided(id);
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
        <Button onClick={retry}>
          Retry <span className="unseen">{song.title}</span>
        </Button>
      )}
      {problem !== undefined && <Notice>{problem}</Notice>}
    </li>
  );
}
