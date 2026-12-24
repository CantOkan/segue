import { useId } from "react";
import { position } from "../../copy/move";
import type { List } from "./choice";

interface Props {
  /** The playlists that are moved. */
  playlists: List[];
  areLikesMoved: boolean;
  /** Undefined: the usual order. */
  first: readonly number[] | undefined;
  onChange: (first: readonly number[] | undefined) => void;
}

export function FirstSongs({ playlists, areLikesMoved, first, onChange }: Props) {
  const name = useId();
  const places = playlists.map((one) => one.id);
  const inFront = first?.filter((id) => places.includes(id)) ?? [];
  return (
    <fieldset className="first-songs">
      <legend>
        <h2>Which songs go first?</h2>
      </legend>
      <label>
        <input
          type="radio"
          name={name}
          checked={first === undefined}
          onChange={() => {
            onChange(undefined);
          }}
        />
        {areLikesMoved ? "Your likes, oldest first" : "In the order of the list above"}
      </label>
      <label>
        <input
          type="radio"
          name={name}
          checked={first !== undefined}
          onChange={() => {
            onChange([]);
          }}
        />
        Playlists, in the order you tick them
      </label>
      {first !== undefined && (
        <ul>
          {playlists.map((one) => {
            const place = inFront.indexOf(one.id) + 1;
            return (
              <li key={one.id}>
                <label>
                  <input
                    type="checkbox"
                    checked={place > 0}
                    onChange={() => {
                      onChange(
                        place > 0 ? inFront.filter((id) => id !== one.id) : [...inFront, one.id],
                      );
                    }}
                  />
                  <span>
                    <bdi>{one.name}</bdi> {place > 0 && <strong>{position(place)}</strong>}
                  </span>
                </label>
              </li>
            );
          })}
        </ul>
      )}
    </fieldset>
  );
}
