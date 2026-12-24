import { type Ref, type SubmitEvent, useImperativeHandle, useRef, useState } from "react";
import type { Keys, Service } from "../../api/client";
import { Button } from "../../ui/Button";
import { Field } from "../../ui/Field";
import { Notice } from "../../ui/Notice";
import { OutsideLink } from "../../ui/OutsideLink";
import { SERVICE_NAMES } from "./names";
import { GOOGLE_CLIENTS, GoogleSteps, SpotifySteps } from "./steps";

export interface TypedKeys {
  focus: () => void;
  /** Hands what is typed to the server, because leaving this page empties it. False if that did
   * not work: then this form has the focus and says why. */
  handOver: () => Promise<boolean>;
}

interface Props {
  service: Service;
  ref: Ref<TypedKeys>;
  /** True if the server took the keys. */
  onConnect: (keys: Keys) => Promise<boolean>;
  /** The same, without going to the sign-in. */
  onKeep: (keys: Keys) => Promise<boolean>;
  /** Why the keys have to be typed after all. */
  asked?: string;
  /** Why connecting with these keys did not work. */
  refused?: string;
}

const FIRST = { id: "Paste the client ID first.", secret: "Paste the client secret first." };
const OR_NOTHING = {
  id: "Paste the client ID too, or empty the client secret. Connecting Spotify empties this page.",
  secret:
    "Paste the client secret too, or empty the client ID. Connecting Spotify empties this page.",
};

/** All steps, with the fields. What is typed stays in this component: no storage, and no cache of
 * TanStack Query. */
export function ConnectForm({ service, ref, onConnect, onKeep, asked, refused }: Props) {
  const [clientId, setClientId] = useState("");
  const [secret, setSecret] = useState("");
  const [isShown, setIsShown] = useState(false);
  const [missing, setMissing] = useState<{ field: "id" | "secret"; text: string }>();
  const idField = useRef<HTMLInputElement>(null);
  const secretField = useRef<HTMLInputElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  const isGoogle = service === "youtube";
  const keys: Keys = isGoogle
    ? { client_id: clientId.trim(), client_secret: secret.trim() }
    : { client_id: clientId.trim() };

  /** Asks for the first field that is empty, if there is one. */
  function lacks(texts: typeof FIRST): boolean {
    const field = !keys.client_id ? "id" : isGoogle && !keys.client_secret ? "secret" : undefined;
    if (field === undefined) return false;
    setMissing({ field, text: texts[field] });
    (field === "id" ? idField : secretField).current?.focus();
    return true;
  }

  useImperativeHandle(ref, () => ({
    focus: () => idField.current?.focus(),
    handOver: async () => {
      if (!keys.client_id && !keys.client_secret) return true;
      if (lacks(OR_NOTHING)) return false;
      const isTaken = await onKeep(keys);
      if (isTaken) setSecret("");
      else button.current?.focus(); // the reason is right above it
      return isTaken;
    },
  }));

  async function connect(event: SubmitEvent) {
    event.preventDefault();
    if (!lacks(FIRST) && (await onConnect(keys))) setSecret("");
  }

  const fields = (
    <>
      {asked && <Notice>{asked}</Notice>}
      <Field
        ref={idField}
        label="Client ID"
        autoComplete="off"
        spellCheck={false}
        value={clientId}
        onChange={(event) => {
          setClientId(event.target.value);
          setMissing(undefined);
        }}
        error={missing?.field === "id" ? missing.text : undefined}
        hint={
          isGoogle
            ? "It ends in .apps.googleusercontent.com."
            : "Spotify also has a client secret. Segue doesn’t need it."
        }
      />
      {isGoogle && (
        <Field
          ref={secretField}
          label="Client secret"
          type={isShown ? "text" : "password"}
          autoComplete="off"
          spellCheck={false}
          value={secret}
          onChange={(event) => {
            setSecret(event.target.value);
            setMissing(undefined);
          }}
          error={missing?.field === "secret" ? missing.text : undefined}
          hint={
            <>
              Google shows it only once. If you don’t have it any more, open your app on{" "}
              <OutsideLink href={GOOGLE_CLIENTS}>Google’s list of clients</OutsideLink> and choose
              “Add Secret”.
            </>
          }
          beside={
            <Button
              kind="text"
              onClick={() => {
                setIsShown(!isShown);
              }}
            >
              {isShown ? "Hide" : "Show"} <span className="unseen">client secret</span>
            </Button>
          }
        />
      )}
    </>
  );
  const Steps = isGoogle ? GoogleSteps : SpotifySteps;

  return (
    <form noValidate onSubmit={(event) => void connect(event)}>
      <Steps
        fields={fields}
        connect={
          <>
            {refused && <Notice>{refused}</Notice>}
            <Button ref={button} kind="main" type="submit">
              Connect {SERVICE_NAMES[service]}
            </Button>
          </>
        }
      />
    </form>
  );
}
