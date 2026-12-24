import { type ReactNode, type SubmitEvent, useRef, useState } from "react";
import { type Service, api } from "../../api/client";
import { leaveFor } from "../../leave";
import { Button } from "../../ui/Button";
import { Field } from "../../ui/Field";
import { Notice } from "../../ui/Notice";
import { OutsideLink } from "../../ui/OutsideLink";
import { SERVICE_NAMES } from "./names";
import { GOOGLE_CLIENTS, GoogleSteps, SpotifySteps } from "./steps";

interface Props {
  service: Service;
  /** They have made their app before, so only the keys are asked for. */
  isAgain: boolean;
  /** Why they have to do it again. */
  children?: ReactNode;
}

/** Everything typed here stays in this component: no storage, and no cache of TanStack Query. */
export function ConnectForm({ service, isAgain, children }: Props) {
  const [clientId, setClientId] = useState("");
  const [secret, setSecret] = useState("");
  const [isShown, setIsShown] = useState(false);
  const [missing, setMissing] = useState<"id" | "secret">();
  const [refusal, setRefusal] = useState<string>();
  const [isSending, setIsSending] = useState(false);
  const [hasAllSteps, setHasAllSteps] = useState(!isAgain);
  const idField = useRef<HTMLInputElement>(null);
  const secretField = useRef<HTMLInputElement>(null);
  const isGoogle = service === "youtube";

  async function connect(event: SubmitEvent) {
    event.preventDefault();
    if (isSending) return;
    const id = clientId.trim();
    if (id === "") {
      setMissing("id");
      idField.current?.focus();
      return;
    }
    if (isGoogle && secret.trim() === "") {
      setMissing("secret");
      secretField.current?.focus();
      return;
    }
    setRefusal(undefined);
    setIsSending(true);
    try {
      const keys = isGoogle ? { client_id: id, client_secret: secret.trim() } : { client_id: id };
      const { open } = await api.connect(service, keys);
      leaveFor(open);
    } catch (error) {
      setRefusal((error as Error).message);
    }
    setSecret("");
    setIsSending(false); // the Back button can bring this very page back
  }

  const fields = (
    <>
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
        error={missing === "id" ? "Paste the client ID first." : undefined}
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
          error={missing === "secret" ? "Paste the client secret first." : undefined}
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
  const button = (
    <>
      {refusal && <Notice>{refusal}</Notice>}
      <Button kind="main" type="submit">
        Connect {SERVICE_NAMES[service]}
      </Button>
    </>
  );
  const Steps = isGoogle ? GoogleSteps : SpotifySteps;

  return (
    <form noValidate onSubmit={(event) => void connect(event)}>
      {hasAllSteps ? (
        <Steps fields={fields} connect={button} />
      ) : (
        <>
          <p>
            {children} Paste the {isGoogle ? "client ID and secret" : "client ID"} of the app you
            made before.
          </p>
          {fields}
          <div className="actions">
            {button}
            <Button
              kind="text"
              onClick={() => {
                setHasAllSteps(true);
              }}
            >
              Show all steps
            </Button>
          </div>
        </>
      )}
    </form>
  );
}
