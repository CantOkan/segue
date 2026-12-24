import { type ComponentProps, type ReactNode, useId } from "react";

interface Props extends ComponentProps<"input"> {
  label: string;
  /** Below the field, for what is good to know before typing. */
  hint?: ReactNode;
  /** What is wrong with what was typed. */
  error?: string;
  /** Next to the field, such as a button that belongs to it. */
  beside?: ReactNode;
}

export function Field({ label, hint, error, beside, ...input }: Props) {
  const id = useId();
  const described = [error && `${id}-error`, hint !== undefined && `${id}-hint`].filter(Boolean);
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <div className="with-button">
        <input
          type="text"
          {...input}
          id={id}
          aria-invalid={error !== undefined}
          aria-describedby={described.join(" ") || undefined}
        />
        {beside}
      </div>
      {error && (
        <p className="error" id={`${id}-error`}>
          {error}
        </p>
      )}
      {hint !== undefined && <p id={`${id}-hint`}>{hint}</p>}
    </div>
  );
}
