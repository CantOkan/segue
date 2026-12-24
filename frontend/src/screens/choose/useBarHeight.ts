import { type RefObject, useEffect } from "react";

/** Tells the style sheet how high the bar at the bottom of the window is, so that the browser
 * scrolls whatever gets the focus to above it. */
export function useBarHeight(bar: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const element = bar.current;
    if (element === null) return;
    const { style } = document.documentElement;
    const observer = new ResizeObserver(() => {
      style.setProperty("--estimate", `${element.offsetHeight}px`);
    });
    observer.observe(element);
    return () => {
      observer.disconnect();
      style.removeProperty("--estimate");
    };
  }, [bar]);
}
