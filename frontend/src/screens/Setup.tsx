import { useQuery } from "@tanstack/react-query";
import { useRef } from "react";
import { Link, Navigate } from "react-router";
import type { Connection, Library } from "../api/client";
import { queries } from "../api/queries";
import { list } from "../copy/words";
import { Notice } from "../ui/Notice";
import { Page } from "../ui/Page";
import type { TypedKeys } from "./setup/ConnectForm";
import { NextStep } from "./setup/NextStep";
import { Part } from "./setup/Part";
import { SignInProblem } from "./setup/SignInProblem";
import { SERVICE_NAMES } from "./setup/names";
import "./setup/setup.css";

export function Setup() {
  const connections = useQuery(queries.connections);
  const move = useQuery(queries.move);
  const spotifyForm = useRef<TypedKeys>(null);
  const googleForm = useRef<TypedKeys>(null);

  const isChoosing = move.data?.state === "choosing";
  const areConnected = connections.data?.every((one) => one.status === "connected") ?? false;
  const isLibraryNeeded = areConnected && isChoosing;
  const library = useQuery({ ...queries.library, enabled: isLibraryNeeded });
  const error = connections.error ?? move.error ?? (isLibraryNeeded ? library.error : null);

  if (move.data?.cleaned_up) return <Navigate to="/finished" replace />;
  if (connections.data === undefined || move.data === undefined) {
    if (!error) return null; // no heading yet that could turn out to be wrong
    return (
      <Page title="Set up can’t be shown">
        <Notice>{error.message}</Notice>
      </Page>
    );
  }
  return (
    <Page isNarrow {...heading(connections.data, isChoosing, library.data)}>
      <SignInProblem />
      {connections.data.map((one) => (
        <Part
          key={one.service}
          connection={one}
          form={one.service === "spotify" ? spotifyForm : googleForm}
          otherForm={one.service === "spotify" ? googleForm : spotifyForm}
          isLater={isLater(one, connections.data)}
        />
      ))}
      {error && <Notice>{error.message}</Notice>}
      {areConnected && !isChoosing && (
        <div className="next">
          <Link className="button main" to="/">
            Back to the move
          </Link>
        </div>
      )}
      {isLibraryNeeded && !error && library.data && <NextStep library={library.data} />}
      {isLibraryNeeded && !error && !library.data && (
        <p className="next">Reading your YouTube playlists.</p>
      )}
    </Page>
  );
}

/** One thing at a time: Google comes after Spotify, unless somebody has begun with Google. */
function isLater(one: Connection, all: Connection[]): boolean {
  const first = all[0];
  return one !== first && first?.status === null && one.status === null && !one.has_keys;
}

/** What is going on, and what comes next. */
function heading(
  connections: Connection[],
  isChoosing: boolean,
  library?: Library,
): { title: string; lead?: string } {
  const [first, second] = connections.filter((one) => one.status !== "connected");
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
  const ended = connections.filter((one) => one.status === "expired");
  if (ended.length > 0) {
    return { title: `Access to ${list(ended.map((one) => SERVICE_NAMES[one.service]))} has ended` };
  }
  if (second === undefined) {
    const name = SERVICE_NAMES[first.service];
    return {
      title: `Now connect ${name}`,
      lead: first.has_keys ? undefined : `One more app to register, this time with ${name}.`,
    };
  }
  return {
    title: "Connect Spotify and Google",
    lead: "Both only let registered apps in, so you register your own copy of Segue with each. Registering is free, needs no coding, and you do it once.",
  };
}
