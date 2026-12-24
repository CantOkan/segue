import { Link } from "react-router";
import type { Service } from "../../api/client";
import { SERVICE_NAMES } from "./names";

interface Props {
  service: Service;
  kind?: "main" | "plain";
}

export function SignInAgain({ service, kind = "main" }: Props) {
  return (
    <Link className={`button ${kind}`} to="/setup">
      Sign in to {SERVICE_NAMES[service]} again
    </Link>
  );
}

/** In the place of a button that needs this service, while Segue has no access to it. */
export function AccessEnded({ service, kind }: Props) {
  return (
    <>
      <p>Access to {SERVICE_NAMES[service]} has ended.</p>
      <SignInAgain service={service} kind={kind} />
    </>
  );
}
