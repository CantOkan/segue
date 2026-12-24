import { useEffect, useRef, useState } from "react";

const EVERY = 10_000;

/** For a live region with a text that keeps changing: the newest text, but a new one only every
 * 10 seconds, so that a screen reader gets to the end of it. An empty text counts at once. */
export function useSpoken(text: string): string {
  const [spoken, setSpoken] = useState("");
  const spokenAtRef = useRef(-Infinity);

  useEffect(() => {
    if (text === spoken) return;
    const wait = text === "" ? 0 : spokenAtRef.current + EVERY - Date.now();
    const timer = setTimeout(() => {
      if (text !== "") spokenAtRef.current = Date.now();
      setSpoken(text);
    }, wait);
    return () => {
      clearTimeout(timer);
    };
  }, [text, spoken]);

  return spoken;
}
