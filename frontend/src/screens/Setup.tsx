import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import type { Connection, Library, Service } from "../api/client";
import { queries } from "../api/queries";
import { list } from "../copy/words";
import { Notice } from "../ui/Notice";
import { Page } from "../ui/Page";
import { NextStep } from "./setup/NextStep";
import { Part } from "./setup/Part";
import { SignInProblem } from "./setup/SignInProblem";
import { SERVICE_NAMES } from "./setup/names";
import "./setup/setup.css";

const SERVICES: Service[] = ["spotify", "youtube"];

export function Setup() {
  const connections = useQuery(queries.connections);
  const move = useQuery(queries.move);
  const isChoosing = move.data?.state === "choosing";
  const areConnected =
    connections.data !== undefined && missing(connections.data).length === 0;
  const library = useQuery({ ...queries.library, enabled: areConnected && isChoosing });

  const error = connections.error ?? move.error ?? library.error;
  return (
    <Page {...heading(connections.data ?? [], isChoosing, library.data)}>
      <SignInProblem />
      {connections.data &&
        SERVICES.map((service) => (
          <Part key={service} service={service} connection={find(connections.data, service)} />
        ))}
      {error && <Notice>{error.message}</Notice>}
      {areConnected && !error && move.data && (
        <div className="next">
          {!isChoosing && (
            <Link className="button main" to="/">
              Back to the move
            </Link>
          )}
          {isChoosing && library.data && <NextStep library={library.data} />}
          {isChoosing && !library.data && <p>Reading your YouTube playlists.</p>}
        </div>
      )}
    </Page>
  );
}

function find(connections: Connection[], service: Service): Connection | undefined {
  return connections.find((one) => one.service === service);
}

function missing(connections: Connection[]): Service[] {
  return SERVICES.filter((service) => find(connections, service)?.status !== "connected");
}

/** What is going on, and what comes next. */
function heading(
  connections: Connection[],
  isChoosing: boolean,
  library?: Library,
): { title: string; lead?: string } {
  const [first, second] = missing(connections);
  if (first === undefined) {
    if (!isChoosing) return { title: "Both accounts are connected" };
    if (library?.reading) {
      return {
        title: "Reading your Spotify library",
        lead: "Segue saves it on this computer. Nothing is added to YouTube yet.",
      };
    }
    return {
      title: "Both accounts are connected",
      lead: library?.lists.length
        ? "Your Spotify library is saved on this computer."
        : "Next, Segue reads your Spotify library and saves it on this computer. Nothing is added to YouTube yet.",
    };
  }
  const ended = SERVICES.filter((one) => find(connections, one)?.status === "expired");
  if (ended.length > 0) {
    return {
      title: `Sign in to ${list(ended.map((one) => SERVICE_NAMES[one]))} again`,
      lead: "Segue’s access has ended.",
    };
  }
  if (second === undefined) {
    return {
      title: `Now connect ${SERVICE_NAMES[first]}`,
      lead: `One more app to register, this time with ${SERVICE_NAMES[first]}.`,
    };
  }
  return {
    title: "Connect Spotify and Google",
    lead: "Spotify and Google only let registered apps in, so you register your copy of Segue with each of them. It’s free, needs no coding, and you do it once.",
  };
}
