import type { ComponentProps } from "react";

interface Props extends ComponentProps<"button"> {
  /** "main": the one thing to do in this part of the screen. "text": the least important. */
  kind?: "main" | "plain" | "text";
}

export function Button({ kind = "plain", ...rest }: Props) {
  return <button type="button" {...rest} className={`button ${kind}`} />;
}
