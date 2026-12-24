import { useRef, useState } from "react";
import { ApiError } from "../api/client";

interface Options {
  /** Asks again for what the page says. If the server refuses the action, this comes first, so
   * that the reason never stands next to something that is no longer true. */
  askAgain?: () => Promise<unknown>;
}

/** For buttons that ask the server for something: one thing at a time, and what went wrong. */
export function useAction() {
  const [problem, setProblem] = useState<string>();
  const isBusyRef = useRef(false);

  async function act(action: () => Promise<void>, { askAgain }: Options) {
    if (isBusyRef.current) return;
    isBusyRef.current = true;
    setProblem(undefined);
    try {
      await action();
    } catch (error) {
      if (askAgain && error instanceof ApiError && error.isAnswer) await askAgain();
      setProblem((error as Error).message);
    } finally {
      isBusyRef.current = false;
    }
  }

  return {
    problem,
    run: (action: () => Promise<void>, options: Options = {}) => void act(action, options),
  };
}
