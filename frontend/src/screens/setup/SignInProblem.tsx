import { type ReactNode, useEffect, useState } from "react";
import { useSearchParams } from "react-router";
import { Notice } from "../../ui/Notice";
import { OutsideLink } from "../../ui/OutsideLink";
import { YOUTUBE_API } from "./steps";

const FAILED =
  "The sign-in didn’t work. Connect again. If it fails once more, a key may be wrong: then choose “Use other keys”.";

/** The codes that the server puts in the address after a sign-in that did not work. */
const TEXTS: Record<string, ReactNode> = {
  expired_link: "The sign-in took too long, or Segue was restarted meanwhile. Connect again.",
  denied: "You didn’t give permission, so nothing was connected. Connect again and allow access.",
  failed: FAILED,
  spotify_unreachable: unreachable("Spotify"),
  youtube_unreachable: unreachable("YouTube"),
  api_off: (
    <>
      YouTube Data API v3 isn’t enabled in your Google project.{" "}
      <OutsideLink href={YOUTUBE_API}>Enable it</OutsideLink>, wait a minute, then connect again.
    </>
  ),
  no_channel:
    "This Google account has no YouTube channel. Open YouTube, create one, then connect again.",
  other_account:
    "You signed in with a different account than before, and a move can’t change accounts halfway. Connect again with the account it started with.",
};

function unreachable(service: string): string {
  return `Segue can’t reach ${service} right now. Check this computer’s internet connection, then connect again.`;
}

export function SignInProblem() {
  const [address, setAddress] = useSearchParams();
  const [code] = useState(address.get("problem"));
  const isInAddress = address.has("problem");

  useEffect(() => {
    // Otherwise the message would come back with every reload.
    if (isInAddress) setAddress({}, { replace: true });
  }, [isInAddress, setAddress]);

  if (code === null) return null;
  return <Notice>{Object.hasOwn(TEXTS, code) ? TEXTS[code] : FAILED}</Notice>;
}
