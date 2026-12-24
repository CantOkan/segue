import { useRef, useState } from "react";

/** For buttons that ask the server for something: one thing at a time, and what went wrong. */
export function useAction() {
  const [problem, setProblem] = useState<string>();
  const isBusyRef = useRef(false);

  async function act(action: () => Promise<void>) {
    if (isBusyRef.current) return;
    isBusyRef.current = true;
    setProblem(undefined);
    try {
      await action();
    } catch (error) {
      setProblem((error as Error).message);
    } finally {
      isBusyRef.current = false;
    }
  }

  return { problem, run: (action: () => Promise<void>) => void act(action) };
}
