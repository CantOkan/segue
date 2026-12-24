import { useId } from "react";
import { largeList, madeBy } from "../../copy/limits";
import { count } from "../../copy/words";
import type { List } from "./choice";

interface Props {
  list: List;
  isTicked: boolean;
  /** Set if YouTube has a playlist of this name already. */
  mode: List["mode"] | undefined;
  /** How many songs of a list YouTube Music shows. */
  listSize: number | undefined;
  onTick: (isTicked: boolean) => void;
  onMode: (mode: List["mode"]) => void;
}

export function ListRow({ list, isTicked, mode, listSize, onTick, onMode }: Props) {
  const id = useId();
  const canMove = list.movable === "yes";
  const note = noteFor(list, listSize);
  return (
    <li className={canMove ? undefined : "off"}>
      <label className="row">
        <input
          type="checkbox"
          checked={isTicked}
          disabled={!canMove}
          aria-describedby={note && `${id}-note`}
          onChange={(event) => {
            onTick(event.target.checked);
          }}
        />{" "}
        {list.kind === "liked" ? <strong>Liked songs</strong> : <bdi>{list.name}</bdi>}{" "}
        {/* Spotify does not say how many songs there are in the others. */}
        {canMove && <span>{count(list.songs, "song")}</span>}
      </label>
      {note && (
        <p className="more" id={`${id}-note`}>
          {note}
        </p>
      )}
      {isTicked && mode !== undefined && list.songs > 0 && (
        <fieldset className="more">
          <legend>
            <span className="unseen">{list.name}:</span> You already have a playlist with this name
            on YouTube.
          </legend>
          {MODES.map(([value, label]) => (
            <label key={value}>
              <input
                type="radio"
                name={`${id}-mode`}
                checked={mode === value}
                onChange={() => {
                  onMode(value);
                }}
              />
              {label}
            </label>
          ))}
        </fieldset>
      )}
    </li>
  );
}

const MODES = [
  ["append", "Add missing songs to it"],
  ["new", "Make a new playlist"],
] as const;

function noteFor(list: List, listSize: number | undefined): string | undefined {
  if (list.movable !== "yes") return madeBy[list.movable];
  if (list.songs === 0 && list.kind === "playlist") return "Empty, so Segue won’t create it.";
  if (listSize !== undefined && list.songs > listSize) return largeList(listSize);
  return undefined;
}
