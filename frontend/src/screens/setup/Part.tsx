import { useQueryClient } from "@tanstack/react-query";
import { type RefObject, useId, useRef, useState } from "react";
import { type ApiError, type Connection, type Keys, api } from "../../api/client";
import { queries } from "../../api/queries";
import { leaveFor } from "../../leave";
import { Button } from "../../ui/Button";
import { Notice } from "../../ui/Notice";
import { useKeepFocus } from "../../ui/useKeepFocus";
import { ConnectForm, type TypedKeys } from "./ConnectForm";
import { KnownKeys } from "./KnownKeys";
import { SERVICE_NAMES } from "./names";

interface Props {
  connection: Connection;
  form: RefObject<TypedKeys | null>;
  /** The form of the other service, which loses what is typed there when this page is left. */
  otherForm: RefObject<TypedKeys | null>;
  /** The other service comes first, so these steps are closed. */
  isLater: boolean;
}

/** One of the two services: one line if it is connected, otherwise how to connect it. Keys that
 * the server knows are never asked for again. */
export function Part({ connection, form, otherForm, isLater }: Props) {
  const { service, status, account_name: account, has_keys: hasKeys } = connection;
  const name = SERVICE_NAMES[service];
  const isConnected = status === "connected";
  const id = useId();
  const client = useQueryClient();
  const button = useRef<HTMLButtonElement>(null);
  // What was opened by hand. Early steps do not stay open once their keys are known.
  const [opened, setOpened] = useState<"early" | "again">();
  const kind = isLater ? "early" : "again";
  const isOpen = opened === kind;
  const [isSending, setIsSending] = useState(false);
  const [refusal, setRefusal] = useState<{ text: string; wasTyped: boolean }>();
  const keepFocus = useKeepFocus(() => {
    (button.current ?? form.current)?.focus();
  });

  /** Goes to the sign-in, without keys: with those that the server knows. */
  async function connect(keys: Keys = {}): Promise<boolean> {
    if (isSending) return false;
    setRefusal(undefined);
    setIsSending(true);
    let isTaken = false;
    try {
      if ((await otherForm.current?.handOver()) ?? true) {
        const { open } = await api.connect(service, keys);
        isTaken = true;
        leaveFor(open);
      }
    } catch (error) {
      const { message, isAnswer } = error as ApiError;
      // The server can know other keys than this page thinks, for example after a restart.
      if (isAnswer) await client.invalidateQueries(queries.connections);
      setRefusal({ text: message, wasTyped: keys.client_id !== undefined });
    }
    setIsSending(false); // the Back button can bring this very page back
    return isTaken;
  }

  /** Lets the server remember keys without a sign-in, because leaving this page empties it. */
  async function keep(keys: Keys): Promise<boolean> {
    setRefusal(undefined);
    try {
      await api.connect(service, keys); // it remembers the keys of every attempt
    } catch (error) {
      const { message, isAnswer } = error as ApiError;
      if (!isAnswer) throw error; // not about these keys, so the pressed button says it
      setRefusal({ text: message, wasTyped: true });
      return false;
    }
    client.setQueryData(queries.connections.queryKey, (all) =>
      all?.map((one) => (one.service === service ? { ...one, has_keys: true } : one)),
    );
    return true;
  }

  const toggle = (
    <Button
      kind="text"
      aria-expanded={isOpen}
      onClick={() => {
        setOpened(isOpen ? undefined : kind);
      }}
    >
      {toggleText({ hasKeys, isLater, isOpen })} <span className="unseen">for {name}</span>
    </Button>
  );
  const isFormShown = isOpen || !(hasKeys || isConnected || isLater);
  const steps = isFormShown && (
    <ConnectForm
      ref={form}
      service={service}
      onConnect={connect}
      onKeep={keep}
      asked={refusal?.wasTyped === false ? refusal.text : undefined}
      refused={refusal?.wasTyped ? refusal.text : undefined}
    />
  );
  const notice = refusal && !isFormShown && <Notice>{refusal.text}</Notice>;

  if (isConnected) {
    return (
      <section className="part connected" aria-label={name} {...keepFocus}>
        <div className="line">
          <p>
            {name} is connected{account !== null && ` as ${account}`}.
          </p>
          <div className="actions">
            {hasKeys && (
              <Button ref={button} kind="text" onClick={() => void connect()}>
                Sign in again <span className="unseen">to {name}</span>
              </Button>
            )}
            {toggle}
          </div>
        </div>
        {notice}
        {steps}
      </section>
    );
  }
  if (isLater) {
    return (
      <section className="part" aria-labelledby={id} {...keepFocus}>
        <div className="line">
          <div>
            <h2 id={id}>{name}</h2>
            <p>This comes after Spotify.</p>
          </div>
          {toggle}
        </div>
        {steps}
      </section>
    );
  }
  return (
    <section className="part" aria-labelledby={id} {...keepFocus}>
      <h2 id={id}>{name}</h2>
      {status === "expired" && <p>Sign in to {name} again to continue.</p>}
      {status === null && !isFormShown && <KnownKeys service={service} />}
      {notice}
      {hasKeys && (
        <div className="actions">
          {!isFormShown && (
            <Button ref={button} kind="main" onClick={() => void connect()}>
              Connect {name}
            </Button>
          )}
          {toggle}
        </div>
      )}
      {steps}
    </section>
  );
}

function toggleText(facts: { hasKeys: boolean; isLater: boolean; isOpen: boolean }): string {
  if (facts.isLater) return facts.isOpen ? "Hide the steps" : "Show the steps";
  return facts.hasKeys ? "Use other keys" : "Sign in again";
}
