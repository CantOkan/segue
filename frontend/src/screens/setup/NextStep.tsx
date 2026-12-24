import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { type Library, api } from "../../api/client";
import { queries } from "../../api/queries";
import { Button } from "../../ui/Button";
import { Notice } from "../../ui/Notice";
import { useKeepFocus } from "../../ui/useKeepFocus";
import { useSpoken } from "../../ui/useSpoken";

/** Both accounts are connected: read the library, then go on to choose from it. */
export function NextStep({ library }: { library: Library }) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const [refusal, setRefusal] = useState<string>();
  const wasReadingRef = useRef(false);
  const progress = useRef<HTMLParagraphElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const keepFocus = useKeepFocus(() => {
    (progress.current ?? button.current)?.focus();
  });
  const spoken = useSpoken(library.reading ?? "");

  useEffect(() => {
    if (library.reading !== null) {
      wasReadingRef.current = true;
    } else if (wasReadingRef.current) {
      wasReadingRef.current = false;
      if (library.problem === null) void navigate("/choose");
    }
  }, [library, navigate]);

  async function read() {
    setRefusal(undefined);
    try {
      await api.readLibrary();
      wasReadingRef.current = true; // a small library can be read before the next question
      await client.invalidateQueries(queries.library);
    } catch (error) {
      setRefusal((error as Error).message);
    }
  }

  const isReading = library.reading !== null;
  const isRead = !isReading && library.lists.length > 0;
  const problem = refusal ?? library.problem;
  return (
    <div className="next" {...keepFocus}>
      <div className="unseen" role="status">
        {spoken}
      </div>
      {isReading && (
        <p ref={progress} tabIndex={-1}>
          {library.reading}
        </p>
      )}
      {isRead && (
        <Link className="button main" to="/choose">
          Choose what to move
        </Link>
      )}
      {!isReading && !isRead && (
        <>
          {problem !== null && <Notice>{problem}</Notice>}
          <Button ref={button} kind="main" onClick={() => void read()}>
            Read my Spotify library
          </Button>
        </>
      )}
    </div>
  );
}
