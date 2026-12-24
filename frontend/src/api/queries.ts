import { QueryClient, keepPreviousData, queryOptions } from "@tanstack/react-query";
import { type Library, type MoveState, api } from "./client";
import { whenSaved } from "./saving";

/** Begins the key of `queries.songTest` in every state. */
export const SONG_TEST = ["song-test"] as const;

export const queries = {
  connections: queryOptions({ queryKey: ["connections"], queryFn: api.connections }),
  library: queryOptions({
    queryKey: ["library"],
    queryFn: afterSaving<Library>(api.library),
    // The server tells how a read is going only when it is asked.
    refetchInterval: ({ state }) => (state.data?.reading ? 1000 : false),
  }),
  byHand: queryOptions({ queryKey: ["by-hand"], queryFn: api.byHand }),
  limits: queryOptions({ queryKey: ["limits"], queryFn: api.limits }),
  move: queryOptions({ queryKey: ["move"], queryFn: api.move }),
  shelf: queryOptions({ queryKey: ["shelf"], queryFn: afterSaving(api.shelf) }),
  review: queryOptions({ queryKey: ["review"], queryFn: api.review }),
  skipped: queryOptions({ queryKey: ["skipped"], queryFn: api.skipped }),
  failures: queryOptions({ queryKey: ["failures"], queryFn: api.failures }),
  /** Which songs these are depends on the state of the move. The answer says which state it is
   * for, so that a page can keep what it shows until the songs for the next one are there. */
  songTest: (state: MoveState) =>
    queryOptions({
      queryKey: [...SONG_TEST, state],
      queryFn: afterSaving(async () => ({ ...(await api.songTest()), state })),
      placeholderData: keepPreviousData,
      gcTime: 0, // a consent button never shows what was chosen before
    }),
};

/** For what depends on the choice. */
function afterSaving<T>(read: () => Promise<T>) {
  return async ({ client }: { client: QueryClient }) => {
    await whenSaved(client);
    return read();
  };
}

export function newQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      // Segue runs on this computer: it answers without the internet too, and if it does not
      // answer, asking again at once does not help. That includes the parts of a page that appear
      // with the error message and want the same data.
      queries: { networkMode: "always", retry: false, retryOnMount: false },
    },
  });
}
