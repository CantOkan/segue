import { useId, useState } from "react";
import type { Connection, Service } from "../../api/client";
import { Button } from "../../ui/Button";
import { ConnectForm } from "./ConnectForm";
import { SERVICE_NAMES } from "./names";

/** One of the two services: how to connect it, or one line that says it is. */
export function Part({ service, connection }: { service: Service; connection?: Connection }) {
  const name = SERVICE_NAMES[service];
  const id = useId();
  const [isOpen, setIsOpen] = useState(false);

  if (connection?.status === "connected") {
    const account = connection.account_name;
    return (
      <section className="part connected" aria-label={name}>
        <div className="line">
          <p>
            {name} is connected{account !== null && ` as ${account}`}.
          </p>
          <Button
            kind="text"
            aria-expanded={isOpen}
            onClick={() => {
              setIsOpen(!isOpen);
            }}
          >
            Sign in again <span className="unseen">to {name}</span>
          </Button>
        </div>
        {isOpen && <ConnectForm service={service} isAgain />}
      </section>
    );
  }
  return (
    <section className="part" aria-labelledby={id}>
      <h2 id={id}>{name}</h2>
      <ConnectForm service={service} isAgain={connection !== undefined}>
        Sign in to {name} again to continue.
      </ConnectForm>
    </section>
  );
}
