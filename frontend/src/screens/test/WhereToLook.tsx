import { Fragment } from "react";
import type { SongTest } from "../../api/client";
import { OutsideLink } from "../../ui/OutsideLink";

export const YOUTUBE_MUSIC = "https://music.youtube.com";
const LIKED_MUSIC = "LM";

/** Links to the lists that the songs of the test are in: "a, b and c". */
export function WhereToLook({ songTest }: { songTest: SongTest }) {
  const places = fewestPlaces(songTest);
  return places.map((place, index) => (
    <Fragment key={index}>
      {index > 0 && (index === places.length - 1 ? " and " : ", ")}
      <OutsideLink href={`${YOUTUBE_MUSIC}/playlist?list=${place.playlist_id ?? LIKED_MUSIC}`}>
        {place.kind === "liked" ? "Liked Music" : `“${place.name}”`}
      </OutsideLink>
    </Fragment>
  ));
}

/** Without the places where nothing is to be seen that was not in one before. */
function fewestPlaces({ places }: SongTest): SongTest["places"] {
  const seen = new Set<number>();
  return places.filter((place) => {
    const isNeeded = place.songs.some((id) => !seen.has(id));
    for (const id of place.songs) seen.add(id);
    return isNeeded;
  });
}
