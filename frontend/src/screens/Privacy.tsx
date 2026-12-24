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
          of your two accounts, and your <span className="whole">sign-ins</span>, which are
          encrypted.
        </p>
        <p>
          All of it is in Segue’s data folder. Anyone who can open that folder can read your list of
          songs.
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
          deletes the <span className="whole">sign-ins</span> and everything that came from YouTube.
          Don’t leave it for later: YouTube only allows its data to be kept for 30 days.
        </p>
        <p>
          Your list of songs stays, so that you still have it. To delete it too, delete the data
          folder.
        </p>
        <p>
          You can also end the access at Google itself, on the page with{" "}
          <OutsideLink href="https://security.google.com/settings/security/permissions">
            your account’s connections
          </OutsideLink>
          .
        </p>
      </section>
    </Page>
  );
}
