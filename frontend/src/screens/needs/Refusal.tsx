import { Notice } from "../../ui/Notice";
import type { Sent } from "./useSent";

/** Why the server did not take what was sent about a song, on the row of that song. It can come
 * when the user is at another one, so it is read out with the title. */
export function Refusal({ sent }: { sent: Sent | undefined }) {
  if (sent?.problem === undefined) return null;
  return (
    <Notice>
      <span className="unseen">{sent.title}: </span>
      {sent.problem}
    </Notice>
  );
}
