import black from "./logos/spotify-black.svg";
import white from "./logos/spotify-white.svg";

/** Stands once above a list of titles that come from Spotify. The files are Spotify's own and may
 * not be changed. */
export function SpotifyLogo() {
  return (
    <picture className="spotify">
      <source media="(prefers-color-scheme: dark)" srcSet={white} />
      <img src={black} alt="Spotify" width={88} height={24} />
    </picture>
  );
}
