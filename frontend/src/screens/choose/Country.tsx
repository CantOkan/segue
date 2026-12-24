import { useId } from "react";
import { COUNTRIES } from "./countries";

interface Props {
  country: string | null;
  onChange: (country: string | null) => void;
}

export function Country({ country, onChange }: Props) {
  const id = useId();
  return (
    <div className="field">
      <h2>
        <label htmlFor={id}>Country of your YouTube account</label>
      </h2>
      <select
        id={id}
        value={country ?? ""}
        aria-describedby={`${id}-hint`}
        onChange={(event) => {
          onChange(event.target.value || null);
        }}
      >
        <option value="">Not chosen</option>
        {COUNTRIES.map(({ code, name }) => (
          <option key={code} value={code}>
            {name}
          </option>
        ))}
      </select>
      <p id={`${id}-hint`}>Segue skips videos that can’t be played there.</p>
    </div>
  );
}
