import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { queries } from "./queries";

const MINUTE = 60_000;

/** Asks again for what YouTube's new day changes. While the move is paused, no event says that it
 * has begun. The clock is read every minute, because a computer can sleep through a longer wait. */
export function useNextReset(): void {
  const client = useQueryClient();
  const nextReset = useQuery(queries.limits).data?.next_reset;
  useEffect(() => {
    if (nextReset === undefined) return;
    const timer = setInterval(() => {
      if (Date.now() < Date.parse(nextReset)) return;
      void client.invalidateQueries({ queryKey: queries.limits.queryKey });
      void client.invalidateQueries({ queryKey: queries.shelf.queryKey });
    }, MINUTE);
    return () => {
      clearInterval(timer);
    };
  }, [client, nextReset]);
}
