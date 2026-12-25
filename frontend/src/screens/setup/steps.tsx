import type { ReactNode } from "react";
import { redirectAddress } from "../../api/client";
import { googleAccount, keepPremium } from "../../copy/limits";
import { CopyLine } from "../../ui/CopyLine";
import { OutsideLink } from "../../ui/OutsideLink";
import { FormValues, IfItFails, Step } from "./Step";

interface Props {
  /** The fields for the client ID and, for Google, the secret. */
  fields: ReactNode;
  /** The button that begins the sign-in. */
  connect: ReactNode;
}

const DASHBOARD = "https://developer.spotify.com/dashboard";
const PERSONAL_APP = "https://console.cloud.google.com/auth/overview/personal";
export const YOUTUBE_API = "https://console.cloud.google.com/apis/library/youtube.googleapis.com";
export const GOOGLE_CLIENTS = "https://console.cloud.google.com/auth/clients";

export function SpotifySteps({ fields, connect }: Props) {
  return (
    <>
      <p>{keepPremium} Without it, Spotify doesn’t let Segue read your library.</p>
      <ol className="steps">
        <Step title="Create an app on Spotify">
          <p>
            Sign in and choose “Create app”. If Spotify asks, accept its terms and confirm your
            email address.
          </p>
          <OutsideLink className="button outside" href={DASHBOARD}>
            Open Spotify’s developer dashboard
          </OutsideLink>
        </Step>
        <Step title="Fill in the form">
          <FormValues
            values={[
              ["App name", "Any name you like"],
              ["App description", "Anything you like"],
              ["Redirect URIs", <CopyLine value={redirectAddress("spotify")} what="address" />],
              ["APIs, if Spotify asks", "Web API"],
            ]}
          />
          <p>
            After you paste the address, choose “Add”. Then agree to the terms and choose “Save”.
          </p>
        </Step>
        <Step title="Paste the client ID">
          <p>Spotify now shows your new app, with its “Client ID”.</p>
          {fields}
        </Step>
        <Step title="Connect">
          <p>Spotify asks for your permission, then sends you back here.</p>
          {connect}
          <IfItFails service="Spotify">
            Compare the address and the client ID with those of your Spotify app.
          </IfItFails>
        </Step>
      </ol>
    </>
  );
}

export function GoogleSteps({ fields, connect }: Props) {
  return (
    <>
      <p>YouTube Music is part of Google, so this is where you let Segue add your songs.</p>
      <ol className="steps">
        <Step title="Open Google’s setup">
          <p>Sign in with the Google account you use for YouTube Music.</p>
          <OutsideLink className="button outside" href={PERSONAL_APP}>
            Open Google’s setup for personal apps
          </OutsideLink>
        </Step>
        <Step title="Fill in the form">
          <FormValues
            values={[
              ["Application type", "Web application"],
              [
                "Authorized redirect URIs",
                <CopyLine value={redirectAddress("youtube")} what="address" />,
              ],
              ["Box for AI-powered agents", "Leave it empty"],
            ]}
          />
          <p>Then agree to the terms and choose “Continue”.</p>
        </Step>
        <Step title="Paste the client ID and the client secret">
          <p>Google now shows both. Leave Google’s window open until Google is connected.</p>
          {fields}
        </Step>
        <Step title="Switch on access to YouTube">
          <p>
            Open the page of the YouTube Data API and choose “Enable”. Without it, connecting fails.
            The project named at the top of that page must be the one you just made. Google calls it{" "}
            <span className="whole">“personal-mode-app”</span> unless you chose another name.
          </p>
          <OutsideLink className="button outside" href={YOUTUBE_API}>
            Open YouTube Data API v3
          </OutsideLink>
        </Step>
        <Step title="Connect">
          <p>{googleAccount}</p>
          <p>
            Google asks whether Segue may manage your YouTube account. Segue only adds likes and
            playlists. It never removes anything.
          </p>
          {connect}
          <IfItFails service="Google">
            Compare the address and the client ID with those of your Google app. A new address can
            take a few minutes to work, sometimes longer.
          </IfItFails>
        </Step>
      </ol>
    </>
  );
}
