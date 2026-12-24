import { useState } from "react";

const KEY = "segue-view";

export type View = "shelf" | "list";

/** How this browser shows the songs. A browser that stores nothing begins with the shelf. */
export function useView(): [View, (view: View) => void] {
  const [view, setView] = useState(remembered);
  const change = (next: View) => {
    setView(next);
    try {
      localStorage.setItem(KEY, next);
    } catch {
      // Then the choice holds until the page is closed.
    }
  };
  return [view, change];
}

function remembered(): View {
  try {
    return localStorage.getItem(KEY) === "list" ? "list" : "shelf";
  } catch {
    return "shelf";
  }
}
