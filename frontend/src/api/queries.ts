import { QueryClient, queryOptions } from "@tanstack/react-query";
import { api } from "./client";

export const queries = {
  connections: queryOptions({ queryKey: ["connections"], queryFn: api.connections }),
  library: queryOptions({
    queryKey: ["library"],
    queryFn: api.library,
    // The server tells how a read is going only when it is asked.
    refetchInterval: ({ state }) => (state.data?.reading ? 1000 : false),
  }),
  move: queryOptions({ queryKey: ["move"], queryFn: api.move }),
  shelf: queryOptions({ queryKey: ["shelf"], queryFn: api.shelf }),
};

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
