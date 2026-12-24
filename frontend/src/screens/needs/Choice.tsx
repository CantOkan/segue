import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { type Decision, type ReviewSong, type VideoChoice, api } from "../../api/client";
import { difference, playingTime } from "../../copy/songs";
import { Button } from "../../ui/Button";
import { Field } from "../../ui/Field";
import { Notice } from "../../ui/Notice";
import { OutsideLink } from "../../ui/OutsideLink";
import { YouTubeIcon } from "../../ui/YouTubeIcon";
import { useAction } from "../../ui/useAction";
import { searchAddress, videoAddress } from "../../ui/youtube";

const PASTE = "Paste a YouTube link";

type Song = Pick<ReviewSong, "track_id" | "title" | "artists" | "duration_s" | "candidates">;

interface Props {
  song: Song;
  /** The ID of the element with its title. */
  titleId: string;
  canSkip: boolean;
  /** Instead of videos, if there are none. */
  nothingFound?: string;
  /** Asks again for the songs of the page. */
  askAgain: () => Promise<unknown>;
  onDecided: () => void;
}

/** The videos that Segue has found for a song, and the way to another one. */
export function Choice({
  song,
  titleId,
  canSkip,
  nothingFound = "Segue found no video for this song.",
  askAgain,
  onDecided,
}: Props) {
  const { track_id, candidates } = song;
  const hasCandidates = candidates.length > 0;
  const name = useId();
  const [chosen, setChosen] = useState<string>();
  const [link, setLink] = useState("");
  /** The link, if that is what was sent last. */
  const [sentLink, setSentLink] = useState<string>();
  const linkField = useRef<HTMLInputElement>(null);
  const { problem, run } = useAction();
  const linkProblem = sentLink === link.trim() ? problem : undefined;

  useEffect(() => {
    if (linkProblem !== undefined) linkField.current?.focus(); // there it is read out
  }, [linkProblem]);

  const isLink = !hasCandidates || chosen === PASTE;
  const decision: Decision | undefined = isLink
    ? link.trim() === ""
      ? undefined
      : { link: link.trim() }
    : chosen === undefined
      ? undefined
      : { video_id: chosen };

  const decide = (what: Decision) => {
    run(
      async () => {
        setSentLink("link" in what ? what.link : undefined);
        await api.decide(track_id, what);
        onDecided();
      },
      { askAgain },
    );
  };

  const field = (
    <Field
      ref={linkField}
      label={hasCandidates ? "YouTube link" : PASTE}
      type="url"
      autoComplete="off"
      spellCheck={false}
      value={link}
      onChange={(event) => {
        setLink(event.target.value);
      }}
      error={linkProblem}
      hint={
        <OutsideLink href={searchAddress([song.title, ...song.artists].join(" "))}>
          Search on YouTube Music
        </OutsideLink>
      }
    />
  );

  return (
    <form
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (decision) decide(decision);
      }}
    >
      <fieldset className="choices" aria-labelledby={titleId}>
        {candidates.map((video) => (
          <Row
            key={video.video_id}
            name={name}
            isChosen={chosen === video.video_id}
            onChoose={() => {
              setChosen(video.video_id);
            }}
            beside={
              <OutsideLink href={videoAddress(video.video_id)}>
                <YouTubeIcon />
                <span>
                  Listen <span className="unseen">to {video.title}</span>
                </span>
              </OutsideLink>
            }
          >
            <VideoFacts video={video} song={song} />
          </Row>
        ))}
        {hasCandidates && (
          <Row
            name={name}
            isChosen={isLink}
            onChoose={() => {
              setChosen(PASTE);
            }}
          >
            {PASTE}
          </Row>
        )}
        {!hasCandidates && <p>{nothingFound}</p>}
        {isLink && field}
      </fieldset>
      {problem !== undefined && sentLink === undefined && <Notice>{problem}</Notice>}
      <div className="decide">
        <Button kind="main" type="submit" disabled={decision === undefined}>
          Use this match
        </Button>
        {canSkip && (
          <Button
            kind="text"
            onClick={() => {
              decide({ skip: true });
            }}
          >
            Skip this song
          </Button>
        )}
      </div>
    </form>
  );
}

interface RowProps {
  name: string;
  isChosen: boolean;
  onChoose: () => void;
  children: ReactNode;
  beside?: ReactNode;
}

function Row({ name, isChosen, onChoose, children, beside }: RowProps) {
  return (
    <div className={isChosen ? "choice chosen" : "choice"}>
      <label>
        <input type="radio" name={name} checked={isChosen} onChange={onChoose} />
        {children}
      </label>
      {beside}
    </div>
  );
}

function VideoFacts({ video, song }: { video: VideoChoice; song: Song }) {
  const { title, channel, duration_s } = video;
  const apart = duration_s === null ? undefined : difference(duration_s, song.duration_s);
  return (
    <>
      <bdi>{title}</bdi> <bdi className="by">{channel}</bdi>{" "}
      <span className="time">
        {duration_s === null ? "Length unknown" : playingTime(duration_s)}
      </span>
      {apart !== undefined && <span className="apart"> {apart}</span>}
    </>
  );
}
