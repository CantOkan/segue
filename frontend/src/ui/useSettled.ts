import { useEffect, useState } from "react";

const QUIET = 800;

/** For a live region with a text that changes with every click: the newest text, once there was no
 * other for a moment. */
export function useSettled(text: string): string {
  const [settled, setSettled] = useState("");

  useEffect(() => {
    const timer = setTimeout(() => {
      setSettled(text);
    }, QUIET);
    return () => {
      clearTimeout(timer);
    };
  }, [text]);

  return settled;
}
