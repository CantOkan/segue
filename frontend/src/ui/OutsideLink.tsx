import type { ReactNode } from "react";

/** A link to a page that is not Segue's. It opens in a new tab, so that this page stays. */
export function OutsideLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noreferrer">
      {children}
      <span className="unseen"> (opens in a new tab)</span>
    </a>
  );
}
