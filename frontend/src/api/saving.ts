// A choice is saved a moment after a click, and the person can be on the next page by then. What
// that page reads must not be older than the choice.

import type { QueryClient } from "@tanstack/react-query";

const saves = new WeakMap<QueryClient, Promise<unknown>>();

/** Whatever waits for `whenSaved` waits for this, too. */
export function saveFirst(client: QueryClient, save: Promise<void>): void {
  saves.set(client, Promise.all([saves.get(client), save]));
}

export async function whenSaved(client: QueryClient): Promise<void> {
  await saves.get(client);
}
