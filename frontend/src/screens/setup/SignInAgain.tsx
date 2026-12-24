import { Link } from "react-router";
import type { Service } from "../../api/client";
import { SERVICE_NAMES } from "./names";

export function SignInAgain({ service }: { service: Service }) {
  return (
    <Link className="button main" to="/setup">
      Sign in to {SERVICE_NAMES[service]} again
    </Link>
  );
}

/** In the place of a button that needs this service, while Segue has no access to it. */
export function AccessEnded({ service }: { service: Service }) {
  return (
    <>
      <p>Access to {SERVICE_NAMES[service]} has ended.</p>
      <SignInAgain service={service} />
    </>
  );
}
