/** Goes to a page outside Segue, in this tab. On its own, so that tests can watch it. */
export function leaveFor(address: string): void {
  window.location.assign(address);
}
