import { CopyLine } from "../ui/CopyLine";
import { OutsideLink } from "../ui/OutsideLink";
import { Page } from "../ui/Page";

export function Privacy() {
  return (
    <Page
      title="Your data stays on this computer"
      lead="Segue has no server of its own. It talks to Spotify and Google straight from here, and to nobody else."
    >
      <section className="part">
        <h2>What Segue stores</h2>
        <p>
          Your Spotify library: liked songs, playlists, albums, podcasts and the artists you follow.
          Which YouTube video belongs to which song, and what was added to your account. The names
          of your two accounts, your <span className="whole">sign-ins</span>, and the client IDs
          and the client secret of the apps you registered.
        </p>
        <p>
          All of it is in Segue’s data folder. The <span className="whole">sign-ins</span> and the
          client secret are encrypted, but the key for that is in the same folder, unless you set
          APP_SECRET_KEY. So anyone who can open the folder can read your list of songs, and could
          also use your <span className="whole">sign-ins</span> and your client secret.
        </p>
      </section>
      <section className="part">
        <h2>What Segue does with Google</h2>
        <p>
          Segue uses YouTube API Services to search for your songs and to add likes and playlists.
          For what Google does with that, see{" "}
          <OutsideLink href="https://policies.google.com/privacy">
            Google’s privacy policy
          </OutsideLink>
          .
        </p>
      </section>
      <section className="part">
        <h2>How to delete it</h2>
        <p>
          When your move is over, choose “Remove access and data”. That ends Segue’s access and
          deletes the <span className="whole">sign-ins</span>, the client IDs, the client secret and
          everything that came from YouTube. Don’t leave it for later: YouTube only allows its data
          to be kept for 30 days.
        </p>
        <p>
          Your list of songs stays, so that you still have it. To delete it too, delete Segue. If you
          use Docker, type this in the folder of Segue. There is no way back.
        </p>
        <CopyLine value="docker compose down -v --rmi local" what="command" />
        <p>
          Without Docker, stop Segue and delete its data folder. That is{" "}
          <span className="whole">backend/data</span> in the folder of Segue, unless you set
          SEGUE_DATA_DIR.
        </p>
        <p>
          The permission you gave at Spotify stays until you remove it yourself:{" "}
          <OutsideLink href="https://www.spotify.com/account/apps/">
            see all apps with access to your Spotify account
          </OutsideLink>
          . At Google, Segue ends it for the account that is connected:{" "}
          <OutsideLink href="https://security.google.com/settings/security/permissions">
            see all apps with access to your Google account
          </OutsideLink>
          .
        </p>
      </section>
    </Page>
  );
}
