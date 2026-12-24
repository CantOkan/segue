import type { ReactNode } from "react";

/** What went wrong and what to do about it. Read out by screen readers as soon as it appears. */
export function Notice({ children }: { children: ReactNode }) {
  return (
    <p className="notice" role="alert">
      {children}
    </p>
  );
}
