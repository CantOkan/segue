import { useSyncExternalStore } from "react";
import { dayNumber } from "../copy/days";

const MINUTE = 60_000;

/** The number of the current day. What uses it is drawn again after midnight, because then the
 * names of days and "tomorrow" mean something else. */
export function useToday(): number {
  return useSyncExternalStore(subscribe, () => dayNumber(new Date()));
}

function subscribe(tell: () => void): () => void {
  const timer = setInterval(tell, MINUTE);
  return () => {
    clearInterval(timer);
  };
}
