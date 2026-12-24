import { type Service, redirectAddress } from "../../api/client";
import { googleAccount } from "../../copy/limits";
import { CopyLine } from "../../ui/CopyLine";
import { OutsideLink } from "../../ui/OutsideLink";
import { SERVICE_NAMES } from "./names";
import { YOUTUBE_API } from "./steps";

/** After an attempt that did not get through: what is left to do, without typing anything. */
export function KnownKeys({ service }: { service: Service }) {
  const name = SERVICE_NAMES[service];
  return (
    <>
      {service === "spotify" ? (
        <p>Segue still has your client ID.</p>
      ) : (
        <p>
          Segue still has your client ID and secret.{" "}
          <OutsideLink href={YOUTUBE_API}>YouTube Data API v3</OutsideLink> must be enabled in your
          Google project. {googleAccount}
        </p>
      )}
      <p>
        If {name} shows an error instead of sending you back, compare this address with the one in
        your {name} app.
        {service === "youtube" && " A new address can take a few minutes to work, sometimes longer."}
      </p>
      <CopyLine value={redirectAddress(service)} what="address" />
    </>
  );
}
