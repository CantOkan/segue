import { OutsideLink } from "../../ui/OutsideLink";
import { SpotifyLogo } from "../../ui/SpotifyLogo";
import { YouTubeIcon } from "../../ui/YouTubeIcon";
import { YOUTUBE_MUSIC } from "../../ui/youtube";
import type { LatestSong } from "./latest";
import "./crossing.css";

/** What Segue does, in one picture: while songs are moving, a record rolls from Spotify to YouTube
 * Music, again and again. Otherwise it lies where the last song has arrived. */
export function Crossing({ song }: { song?: LatestSong }) {
  const place = song === undefined ? "at-start" : song.what === "Moving" ? "rolling" : "at-end";
  return (
    <div className="crossing" role="group" aria-label="From Spotify to YouTube Music">
      <div className="trip">
        <SpotifyLogo />
        <span className="way" aria-hidden="true">
          <span className={`carrier ${place}`}>
            <Record />
          </span>
        </span>
        <OutsideLink href={YOUTUBE_MUSIC}>
          <YouTubeIcon alt="" />
          YouTube Music
        </OutsideLink>
      </div>
      <p>
        {song && (
          <>
            <span className="when">{song.when}</span> {song.what}{" "}
            <strong>
              “<bdi>{song.title}</bdi>”
            </strong>{" "}
            — <bdi>{song.artist}</bdi>
          </>
        )}
      </p>
    </div>
  );
}

/** The two arcs are the light on its grooves. Without them nobody would see it turn. */
function Record() {
  return (
    <svg viewBox="0 0 32 32" width="32" height="32">
      <circle cx="16" cy="16" r="16" fill="var(--ink)" />
      <g fill="none" stroke="var(--background)" strokeWidth="1.5" strokeLinecap="round">
        <path d="M16 3.5A12.5 12.5 0 0 1 28.5 16M16 7A9 9 0 0 1 25 16" />
        <path d="M16 28.5A12.5 12.5 0 0 1 3.5 16M16 25A9 9 0 0 1 7 16" />
      </g>
      <circle cx="16" cy="16" r="5.5" fill="var(--petrol)" />
      <circle cx="16" cy="16" r="1.5" fill="var(--background)" />
    </svg>
  );
}
