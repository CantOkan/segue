import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { type Connection, api } from "../api/client";
import { queries } from "../api/queries";
import { useNextReset } from "../api/useNextReset";
import { secondProject, usage } from "../copy/limits";
import { list } from "../copy/words";
import { leaveFor } from "../leave";
import { Button } from "../ui/Button";
import { Notice } from "../ui/Notice";
import { Page } from "../ui/Page";
import { useAction } from "../ui/useAction";
import { EndOfAccess } from "./end/EndOfAccess";
import { SERVICE_NAMES } from "./setup/names";
import "./settings/settings.css";

/** The accounts, what is left of the day, and the way out. After the clean-up only that is left. */
export function Settings() {
  const move = useQuery(queries.move);
  const connections = useQuery(queries.connections);
  const limits = useQuery(queries.limits);
  useNextReset();

  const error = move.error ?? connections.error ?? limits.error;
  if (error) {
    return (
      <Page title="The settings can’t be shown">
        <Notice>{error.message}</Notice>
      </Page>
    );
  }
  if (!move.data || !connections.data || !limits.data) return null;

  const isOver = move.data.cleaned_up;
  const isNew = connections.data.every((one) => one.status === null);
  return (
    <Page
      title={isOver ? "Segue is signed out of Spotify and Google" : accountsTitle(connections.data)}
    >
      {!isOver && (
        <div className="settings">
          <ul className="rows accounts">
            {connections.data.map((one) => (
              <Account key={one.service} connection={one} />
            ))}
          </ul>
          <section className="part">
            <h2>What YouTube allows each day</h2>
            <p>{usage(limits.data)}</p>
            <p>{secondProject}</p>
          </section>
        </div>
      )}
      {(isOver || !isNew) && <EndOfAccess move={move.data} />}
    </Page>
  );
}

function accountsTitle(connections: Connection[]): string {
  const names = (status: Connection["status"]) =>
    connections.filter((one) => one.status === status).map((one) => SERVICE_NAMES[one.service]);
  const [ended, connected] = [names("expired"), names("connected")];
  if (ended.length > 0) return `Access to ${list(ended)} has ended`;
  if (connected.length === 0) return "Segue isn’t signed in yet";
  const only = connected.length < connections.length ? "only " : "";
  return `Segue is ${only}signed in to ${list(connected)}`;
}

function Account({ connection }: { connection: Connection }) {
  const { service, status, account_name: account, has_keys: hasKeys } = connection;
  const name = SERVICE_NAMES[service];
  const { problem, run } = useAction();
  const [isLeaving, setIsLeaving] = useState(false);

  const signIn = () => {
    run(async () => {
      setIsLeaving(true);
      try {
        const { open } = await api.connect(service, {}); // with the keys that the server knows
        leaveFor(open);
      } finally {
        setIsLeaving(false); // the Back button can bring this very page back
      }
    });
  };

  return (
    <li>
      <span className="service">{name}</span>
      <bdi>
        {status === "connected"
          ? (account ?? "Connected")
          : status === "expired"
            ? "Access has ended"
            : "Not connected"}
      </bdi>
      {status !== null && hasKeys ? (
        <Button
          kind={status === "expired" ? "plain" : "text"}
          isWaiting={isLeaving}
          onClick={signIn}
        >
          Sign in again <span className="unseen">to {name}</span>
        </Button>
      ) : (
        <Link to="/setup">Connect {name}</Link>
      )}
      {problem !== undefined && <Notice>{problem}</Notice>}
    </li>
  );
}
