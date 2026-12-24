import black from "./logos/youtube-icon-black.svg";
import white from "./logos/youtube-icon-white.svg";

/** Stands next to every video that YouTube has found. The files are Google's own and may not be
 * changed. */
export function YouTubeIcon() {
  return (
    <picture className="youtube">
      <source media="(prefers-color-scheme: dark)" srcSet={white} />
      <img src={black} alt="YouTube" height={20} />
    </picture>
  );
}
