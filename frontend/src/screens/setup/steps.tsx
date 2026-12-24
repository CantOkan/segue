import type { ReactNode } from "react";
import { redirectAddress } from "../../api/client";
import { googleAccount, keepPremium } from "../../copy/limits";
import { CopyLine } from "../../ui/CopyLine";
import { OutsideLink } from "../../ui/OutsideLink";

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
      <p>
        Segue reads your library now and once more at the end, and Spotify only allows that with
        Premium. {keepPremium}
      </p>
      <ol className="steps">
        <li>
          <p>
            Open <OutsideLink href={DASHBOARD}>Spotify’s developer dashboard</OutsideLink> and sign
            in. If Spotify asks, accept its terms and confirm your email address. Then choose
            “Create app”.
          </p>
        </li>
        <li>
          <p>
            Enter any name and description. Paste this address under “Redirect URIs” and choose
            “Add”.
          </p>
          <CopyLine value={redirectAddress("spotify")} what="address" />
        </li>
        <li>
          <p>
            If Spotify asks which APIs you will use, choose “Web API”. Agree to the terms and choose
            “Save”. Spotify shows your new app. Copy its “Client ID” and paste it here.
          </p>
          {fields}
        </li>
        <li>
          <p>
            Spotify will ask for your permission, then send you back here. If Spotify shows an error
            instead, compare the address and the client ID with those of your Spotify app.
          </p>
          {connect}
        </li>
      </ol>
    </>
  );
}

export function GoogleSteps({ fields, connect }: Props) {
  return (
    <>
      <p>YouTube Music is part of Google, so this is where you let Segue add your songs.</p>
      <ol className="steps">
        <li>
          <p>
            Open <OutsideLink href={PERSONAL_APP}>Google’s setup for personal apps</OutsideLink>, with
            the Google account you use for YouTube Music.
          </p>
        </li>
        <li>
          <p>
            Choose “Web application” as the application type. Add this address under “Authorized
            redirect URIs”.
          </p>
          <CopyLine value={redirectAddress("youtube")} what="address" />
        </li>
        <li>
          <p>
            If there is a box for AI-powered agents, leave it empty. Agree to the terms and choose
            “Continue”. Google shows a client ID and a client secret. Paste both here, and leave
            Google’s window open until Google is connected.
          </p>
          {fields}
        </li>
        <li>
          <p>
            Open <OutsideLink href={YOUTUBE_API}>YouTube Data API v3</OutsideLink> and choose
            “Enable”. Without it, connecting fails. The project named at the top of that page must be
            the one you just made. Google calls it{" "}
            <span className="whole">“personal-mode-app”</span> unless you chose another name.
          </p>
        </li>
        <li>
          <p>{googleAccount}</p>
          <p>
            Google will ask whether Segue may manage your YouTube account. Segue only adds likes and
            playlists. It never removes anything.
          </p>
          <p>
            If Google shows an error instead, compare the address and the client ID with those of
            your Google app. A new address can take a few minutes to work, sometimes longer.
          </p>
          {connect}
        </li>
      </ol>
    </>
  );
}
