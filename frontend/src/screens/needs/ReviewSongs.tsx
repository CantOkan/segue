import type { Decision, ReviewSong } from "../../api/client";
import { playingTime } from "../../copy/songs";
import { Choice } from "./Choice";
import { Refusal } from "./Refusal";
import { SongTitle, titleId } from "./SongTitle";
import type { Sent } from "./useSent";

interface Props {
  songs: ReviewSong[];
  /** The one whose videos are shown. */
  openId: number | undefined;
  canSkip?: boolean;
  sent: ReadonlyMap<number, Sent>;
  onOpen: (id: number) => void;
  onDecide: (song: ReviewSong, what: Decision) => void;
}

/** Songs that wait for a choice. One is open, and the others are rows that open. */
export function ReviewSongs({ songs, openId, canSkip = true, sent, onOpen, onDecide }: Props) {
  return (
    <ul className="rows needs">
      {songs.map((song) =>
        song.track_id === openId ? (
          <li key={song.track_id} className="open">
            <div className="song">
              <SongTitle song={song} />
              <span className="time">{playingTime(song.duration_s)}</span>
            </div>
            <Choice
              song={song}
              titleId={titleId(song.track_id)}
              canSkip={canSkip}
              sent={sent.get(song.track_id)}
              onDecide={(what) => {
                onDecide(song, what);
              }}
            />
          </li>
        ) : (
          <li key={song.track_id}>
            <h3 id={titleId(song.track_id)} tabIndex={-1}>
              <button
                type="button"
                className="song"
                onClick={() => {
                  onOpen(song.track_id);
                }}
              >
                <bdi className="title">{song.title}</bdi>{" "}
                <bdi className="by">{song.artists.join(", ")}</bdi>{" "}
                <span className="time">{playingTime(song.duration_s)}</span>
              </button>
            </h3>
            <Refusal sent={sent.get(song.track_id)} />
          </li>
        ),
      )}
    </ul>
  );
}
