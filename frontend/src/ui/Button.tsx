import type { ComponentProps } from "react";

interface Props extends ComponentProps<"button"> {
  /** "main": the one thing to do in this part of the screen. "text": the least important. */
  kind?: "main" | "plain" | "text";
  /** Does nothing for the moment, and its text says why. Unlike with "disabled" it keeps the
   * focus. */
  isWaiting?: boolean;
}

export function Button({ kind = "plain", isWaiting = false, onClick, ...rest }: Props) {
  return (
    <button
      type="button"
      aria-disabled={isWaiting || undefined}
      {...rest}
      onClick={isWaiting ? undefined : onClick}
      className={`button ${kind}`}
    />
  );
}
