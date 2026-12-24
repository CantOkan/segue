import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Navigate } from "react-router";
import { api } from "../api/client";
import { queries } from "../api/queries";
import { Button } from "../ui/Button";
import { Notice } from "../ui/Notice";
import { Page } from "../ui/Page";
import { useSpoken } from "../ui/useSpoken";
import { Choices } from "./choose/Choices";
import { idsOf } from "./choose/choice";
import "./choose/choose.css";

const TITLE = "Choose what to move";

export function Choose() {
  const client = useQueryClient();
  const move = useQuery(queries.move);
  const canChoose = move.data?.state === "choosing" || move.data?.state === "ready";
  const library = useQuery({ ...queries.library, enabled: canChoose });
  const [isAsking, setIsAsking] = useState(false);
  const [refusal, setRefusal] = useState<string>();
  const [known, setKnown] = useState<ReadonlySet<number>>();
  const progress = library.data?.reading ?? "";
  const spoken = useSpoken(progress);

  async function read() {
    const before = idsOf(library.data?.lists ?? []);
    setIsAsking(true);
    setRefusal(undefined);
    try {
      await api.readLibrary();
      setKnown(before);
    } catch (error) {
      setRefusal((error as Error).message);
    }
    // Also after a refusal: what was asked for earlier does not have the latest choice.
    await client.invalidateQueries(queries.library);
    setIsAsking(false);
  }

  if (move.data && !canChoose) return <Navigate to="/" replace />;
  const error = move.error ?? library.error;
  if (error) {
    return (
      <Page title={TITLE}>
        <Notice>{error.message}</Notice>
      </Page>
    );
  }
  // An answer from before this visit does not have the latest choice either.
  if (!move.data || !library.data || !library.isFetchedAfterMount) {
    return (
      <Page title={TITLE}>
        <p className="lead">Reading your YouTube playlists.</p>
      </Page>
    );
  }
  if (isAsking || library.data.reading !== null) {
    return (
      <Page
        title="Reading your Spotify library"
        lead="Segue saves it on this computer. This adds nothing to YouTube."
      >
        <div className="unseen" role="status">
          {spoken}
        </div>
        <p className="progress">{progress}</p>
      </Page>
    );
  }
  const problem = refusal ?? library.data.problem;
  if (library.data.lists.length === 0) {
    return (
      <Page
        title="Read your Spotify library first"
        lead="Segue saves it on this computer. This adds nothing to YouTube."
      >
        <div className="problem">
          {problem !== null && <Notice>{problem}</Notice>}
          <Button kind="main" onClick={() => void read()}>
            Read my Spotify library
          </Button>
        </div>
      </Page>
    );
  }
  return (
    <Page
      title={TITLE}
      lead="Your Spotify library is saved on this computer. This page adds nothing to YouTube."
    >
      <Choices
        key={library.data.lists.map((one) => one.id).join()}
        library={{ ...library.data, problem }}
        known={known}
        isTested={move.data.state === "ready"}
        onReadAgain={read}
      />
    </Page>
  );
}
