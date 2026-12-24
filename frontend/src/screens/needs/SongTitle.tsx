import type { ReviewSong } from "../../api/client";

export const titleId = (song: number) => `song-${song}`;

/** The ID in an address such as "#song-12". */
export function songIn(hash: string): number | undefined {
  const [, id] = /^#song-(\d+)$/.exec(hash) ?? [];
  return id === undefined ? undefined : Number(id);
}

/** It can get the focus, and it gives its name to what there is to do about the song. */
export function SongTitle({ song }: { song: Pick<ReviewSong, "track_id" | "title" | "artists"> }) {
  return (
    <>
      <h3 id={titleId(song.track_id)} tabIndex={-1} className="title">
        <bdi>{song.title}</bdi>
      </h3>
      <bdi className="by">{song.artists.join(", ")}</bdi>
    </>
  );
}
