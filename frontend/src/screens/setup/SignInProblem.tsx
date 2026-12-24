import { type ReactNode, useEffect, useState } from "react";
import { useSearchParams } from "react-router";
import { Notice } from "../../ui/Notice";

const FAILED =
  "The sign-in didn’t work. Paste the client ID again, and for Google the client secret too, then connect.";

/** The codes that the server puts in the address after a sign-in that did not work. */
const TEXTS: Record<string, ReactNode> = {
  expired_link: "The sign-in took too long, or Segue was restarted meanwhile. Connect again.",
  denied: "You didn’t give permission, so nothing was connected. Connect again and allow access.",
  failed: FAILED,
  api_off:
    "YouTube Data API v3 isn’t enabled in your Google project. Enable it, wait a minute, then connect again.",
  no_channel:
    "This Google account has no YouTube channel. Open YouTube, create one, then connect again.",
  other_account:
    "You signed in with a different account than before, and a move can’t change accounts halfway. Connect again with the account it started with.",
};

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
