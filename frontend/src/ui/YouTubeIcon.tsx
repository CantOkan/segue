import black from "./logos/youtube-icon-black.svg";
import white from "./logos/youtube-icon-white.svg";

/** Stands next to every video that YouTube has found. The files are Google's own and may not be
 * changed. `alt` is empty where the name is written next to it. */
export function YouTubeIcon({ alt = "YouTube" }: { alt?: string }) {
  return (
    <picture className="youtube">
      <source media="(prefers-color-scheme: dark)" srcSet={white} />
      <img src={black} alt={alt} height={20} />
    </picture>
  );
}
