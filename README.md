# Segue

Segue moves your liked songs and playlists from Spotify to YouTube Music. It runs on your own
computer and takes about 12 days for 1,000 songs, because YouTube limits how much an app can do in a
day. Every song ends up on YouTube Music or on a list that says why it did not.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/shelf-dark.png">
  <img src="docs/images/shelf-light.png" alt="A shelf with one board for each day of the move. Each song is a thin spine. The boards of the past days are filled, today's board is half filled, and the boards of the next days show outlines. A few songs stick up because they need a decision or failed." width="960">
</picture>

One board is one day, and one spine is one song. The songs in this picture are invented.

Not affiliated with Spotify or YouTube.

## What to know first

**It is slow, and that can't be changed.** YouTube lets each person search 100 times a day, and some
songs need two searches. So about 84 songs move each day: 300 songs take about 4 days, 1,000 songs
about 12. Segue tells you the number of days before it adds anything.

**Keep Spotify Premium until Segue says "You can cancel Spotify Premium now."** Spotify only lets
apps like this one read a library if the owner has Premium, and Segue reads yours twice: now, and
once more at the end.

**Some things you have to add yourself.** Segue makes a list of them, with links that search
YouTube Music for you:

- Albums and podcasts, because YouTube doesn't let apps save them.
- Artists you follow, because each one would need a search that a song needs.
- Playlists made by Spotify or by somebody else, because Spotify only lets apps move your own.
- Files from your computer, podcast episodes in playlists, and songs that Spotify no longer has.

Playlists arrive without their picture and without the folders you sorted them into.

**Likes are shared with YouTube.** The songs also appear in your liked videos on YouTube and can
affect what it recommends to you. Segue can't undo a move in one go. That is why it begins with a
test of 5 songs.

**You need:**

- a computer that is on for a while each day, with
  [Docker](https://docs.docker.com/get-docker/desktop/), which is free for personal use
- a Spotify account with Premium
- a Google account with a [YouTube channel](https://support.google.com/youtube/answer/1646861)
- about 20 minutes to set it up, once

## Start Segue

1. Install [Docker Desktop](https://docs.docker.com/get-docker/desktop/) and open it. Docker runs
   Segue in a closed box, so that nothing else has to be installed. At its first start Docker shows
   its terms, and it only runs once you accept them. You don't need an account there: Docker also
   works without signing in.

   On Linux, Docker Engine with Compose works as well. Use version 28.0.0 or newer: with an older
   one, other devices in your network could open Segue. `docker version` shows yours, under
   "Server".
2. On this page on GitHub, choose "Code", then "Download ZIP". Unpack the file. You get a folder
   with a file named `docker-compose.yml` in it.
3. Open a terminal in that folder. On a Mac, open the app Terminal, type `cd` and a space, drag the
   folder into the window and press Return. On Windows, right-click the folder and choose "Open in
   Terminal".
4. Type this and press Return:

   ```
   docker compose up --build -d
   ```

   The first time takes a few minutes, because Docker downloads what Segue is built from.
5. Open <http://127.0.0.1:8321> in your browser. This address works on your computer only.

Segue now shows the steps for Spotify, and after them those for Google. The next two sections are the
same steps in more words.

## Connect Spotify

Spotify and Google only let registered apps in, so you register your copy of Segue with each of
them. Registering is free, needs no coding, and you do it once. You get a client ID, which is the
name of your copy, and from Google also a client secret, which is its password. Don't show them to
anybody.

1. Open [Spotify's developer dashboard](https://developer.spotify.com/dashboard) and sign in. If
   Spotify asks, accept its terms and confirm your email address. Then choose "Create app".
2. Enter any name and description. Paste this address under "Redirect URIs" and choose "Add":

   ```
   http://127.0.0.1:8321/api/connect/spotify/callback
   ```
3. If Spotify asks which APIs you will use, choose "Web API". Agree to the terms and choose "Save".
   Spotify shows your new app. Copy its "Client ID" and paste it into Segue. Spotify also has a
   client secret. Segue doesn't need it.
4. In Segue, choose "Connect Spotify". Spotify asks for your permission and sends you back.

Spotify's own description: [Apps](https://developer.spotify.com/documentation/web-api/concepts/apps).

## Connect Google

YouTube Music is part of Google, so this is where you let Segue add your songs.

1. Open [Google's setup for personal apps](https://console.cloud.google.com/auth/overview/personal)
   with the Google account you use for YouTube Music.
2. Choose "Web application" as the application type. Add this address under "Authorized redirect
   URIs":

   ```
   http://127.0.0.1:8321/api/connect/youtube/callback
   ```
3. If there is a box for AI-powered agents, leave it empty. Agree to the terms and choose
   "Continue". Google shows a client ID and a client secret. Paste both into Segue, and leave
   Google's window open until Google is connected: it shows the secret only once.
4. Open [YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com)
   and choose "Enable". The project named at the top of that page must be the one you just made.
   Google calls it "personal-mode-app" unless you chose another name.
5. In Segue, choose "Connect Google" and sign in with the account that made the project. Other
   accounts don't work. Google asks whether Segue may manage your YouTube account. Segue only adds
   likes and playlists. It never removes anything.

Google's own description:
[Quick setup for personal use](https://support.google.com/cloud/answer/15544987).

## Choose, and test with 5 songs

1. Choose "Read my Spotify library". Segue saves a copy on your computer. You can download it there
   as a file, too.
2. Tick what you want to move. If YouTube already has a playlist of the same name, you decide
   whether Segue adds the missing songs to it or makes a new one. New playlists are private. Their
   description ends with a line like "Moved with Segue (ref 4k7x2m9q)". If Segue is cut off while it
   makes a playlist, it finds it again by this code and doesn't make a second one. After the move,
   you can delete the line.
3. Segue adds 5 songs and asks whether they appeared in YouTube Music. Have a look there before you
   answer. If you can't find them, the account at the top right of YouTube Music must be the one you
   connected, and in its settings "Show your liked music from YouTube" must be on.
4. After your yes, Segue shows what to know before the start. The button says exactly what it will
   add, and to which account.

## The days after

Segue works by itself. You don't need to keep the page open, but your computer has to be on and
awake, with Docker running. When the page tells you when the next songs start, the work of the day is
done.

- **If you miss a day,** nothing is lost. The move takes a day longer.
- **YouTube's day** begins at midnight in California. Segue shows when that is where you are.
- **After you restart your computer,** open Docker Desktop. Segue then starts by itself and goes on
  where it stopped. The setting "Start Docker Desktop when you sign in to your computer" saves you
  that step. If Segue doesn't come back, [start it again](#stop-start-restart).
- **If Segue isn't sure** which video is right for a song, the song waits for you under "Needs you".
  Everything else keeps moving.
- **If your computer has no internet,** Segue tries again every few minutes and goes on by itself. No
  song is lost or counts as failed.
- **If Google asks you to sign in again,** Segue pauses and tells you.

### When the move pauses

**Open Segue once a day.** The move can pause, and only the page can tell you. It then stands still
until you choose "Resume".

| The page says | What to do |
|---|---|
| "Sign in to Google again to continue." | Choose "Sign in to Google again" right below it. On the page that opens, choose "Connect Google", then "Back to the move" and "Resume". |
| "This Google account has no YouTube channel." | Create one on YouTube, then choose "Resume". |
| "10 songs in a row failed because …" | Choose "Resume" to go on with the next songs. Those that failed are under "Needs you". |
| "YouTube didn't respond several times in a row." | Wait a few minutes, then choose "Resume". |
| "Something unexpected went wrong 10 times in a row." | Choose "Resume". |
| "The move is paused." | You chose "Pause", or you have signed in to Google again. Choose "Resume". |

When the day's songs are done, when YouTube asks Segue to slow down, or when there is no connection,
the move goes on by itself. The page says that, too.

## Stop, start, restart

Type these in the folder of Segue, as in step 3 of "Start Segue". Your data stays, and the move goes
on where it stopped.

- **Restart Segue,** when it asks you to:

  ```
  docker compose restart
  ```
- **Start it again,** when `docker compose ps` shows nothing under its headings, or when Segue didn't
  come back together with Docker:

  ```
  docker compose up -d
  ```
- **Stop it.** It then stays stopped, also after you restart Docker or your computer, until you start
  it again with the line above:

  ```
  docker compose stop
  ```

## When something fails

**A song could not be moved.** It is under "Needs you", with the reason and a way to try again or to
choose another video. The other songs go on. Only if ten in a row fail for the same reason, the
[move pauses](#when-the-move-pauses).

**Segue says that you should restart it.** See [Stop, start, restart](#stop-start-restart).

**Spotify or Google shows an error instead of the question for permission.** Compare the address and
the client ID in your app there with those in Segue, letter by letter. At Google, a new address can
take a few minutes to work, sometimes longer. The Google error `client_user_mismatch` means that you
signed in with another account than the one that made the project.

**Connecting Google fails although you gave permission.** YouTube Data API v3 may not be enabled
(step 4), or the account has no YouTube channel. Segue says which one it is.

**The page doesn't open.** Type these in the folder of Segue. The first shows whether it is running.
If it isn't, [start it again](#stop-start-restart). The second shows what it said last:

```
docker compose ps
docker compose logs --tail 20
```

**The terminal shows an error.**

| It says | What to do |
|---|---|
| `Cannot connect to the Docker daemon` or `failed to connect to the docker API` | Open Docker Desktop and wait until it is running. |
| `no configuration file provided` | The terminal is in the wrong folder. Go to the one with `docker-compose.yml`. |
| `address already in use` or `port is already allocated` | Another program uses port 8321. Close it, then start Segue again. The port can't be changed, because Spotify and Google know this address. |
| `Segue cannot start: its key file` … `is empty or damaged` | Type `docker compose run --rm segue rm /data/secret.key`, then [start Segue again](#stop-start-restart). It makes a new key, and you sign in to Spotify and Google once more. Nothing else is lost. |

## The end

When all songs are done, Segue reads Spotify once more, adds what is new in the lists you moved, and
checks that everything is really on YouTube. If all is well, it says "You can cancel Spotify Premium
now." Otherwise it says what speaks against it.

Then choose "Remove access and data" on the same page. Segue signs out of Spotify and Google and
deletes the sign-ins, the client IDs, the client secret and everything that came from YouTube. Don't
leave this for later: YouTube's rules let an app keep its data for 30 days at most. Your songs on
YouTube Music stay. So does your list of songs in Segue, which you can download as JSON or CSV. If
Segue says "Restart Segue to finish deleting.", [do that](#stop-start-restart).

## Delete everything

1. In Segue, choose "Remove access and data", as above.
2. In the folder of Segue, type the line below. It deletes Segue and its data, **your list of songs
   included**, so download that first. There is no way back. Without `-v`, the data stays.

   ```
   docker compose down -v --rmi local
   ```
3. Open the list of [apps with access to your Spotify
   account](https://www.spotify.com/account/apps/) and remove your copy of Segue. It has the name
   that you gave it when you registered it. At Google, Segue has done that itself for the account
   that was connected, unless it told you otherwise. If you had connected another one before, look
   at the list of [apps with access to your Google
   account](https://security.google.com/settings/security/permissions).
4. Delete the two apps you registered. At Spotify, open yours in the
   [dashboard](https://developer.spotify.com/dashboard) and choose "Delete app" in its settings. At
   Google, [shut down the project](https://support.google.com/googleapi/answer/6251787). Google
   deletes it for good after 30 days.
5. Delete the folder.

## Update Segue

Download and unpack it again as in "Start Segue", open a terminal in the new folder and type the same
line. You can do that in the middle of a move. Docker keeps the data apart from the folder, so Segue
goes on where it was. If you have made a file named `.env`, copy it into the new folder first.

## Move a second time

After "Remove access and data", a move can't be continued, and a new one needs an empty data folder.
Download your list of songs first, because this deletes it. Then type:

```
docker compose down -v
docker compose up -d
```

You can use the same two apps again, but not see the client secret a second time: open your app on
[Google's list of clients](https://console.cloud.google.com/auth/clients) and choose "Add Secret".

## Questions

**Why isn't it faster?** YouTube allows 100 searches a day, and separately about 196 likes and
playlist additions. There are faster ways around YouTube's official interface. They break its rules
and could cost you your access to it, so Segue doesn't use them.

**Can I use a second Google project to get more searches?** No. YouTube's
[rules](https://developers.google.com/youtube/terms/developer-policies) allow one project for each
app.

**Is my data sent anywhere?** Only to Spotify and Google, straight from your computer. Segue has no
server and collects no statistics. Your library and your sign-ins are stored on your computer. The
sign-ins are encrypted, but the key is stored next to them, unless you set one of your own: see
[.env.example](.env.example). So treat a copy of this data like a password.

**Does the order stay?** New playlists have exactly the order they had on Spotify. In a playlist that
you had already, the missing songs come at the end.

With likes, Segue can only choose which song it likes first. It goes from the oldest to the newest,
because YouTube is expected to show the newest like on top. Our trial did not note whether it does.
So if the order matters to you, look at it in the test with 5 songs, because Segue can't change it
afterwards. The song that Segue names last should then be on top. Some songs are out of this order:

- If you let playlists go first, the liked songs in them are liked before all others.
- Songs that you had already liked on YouTube keep their place.
- Songs that you approve or try again later are liked later.

**What happens to empty playlists?** Segue doesn't create them.

**What about songs I add on Spotify during the move?** Segue picks them up at the end.

**How does it know which video is right?** It compares title, artist and length, and prefers what
YouTube publishes for the artist. If it isn't sure, it asks you. We tried this with 259 liked songs
of one library. After two corrections of the rules, Segue decided 250 of them by itself, and reading
all these pairs showed no wrong one. Only the last 59 songs were new to the corrected rules. The
details are in the [trial results](docs/trial-results.md).

**What about very long lists?** YouTube Music may only show the newest 5,000 songs in a list.

**Can it run on a server or a NAS?** No. Segue can only be opened on the computer it runs on.

**Can I do it without Spotify Premium?** No. Spotify requires it from the
[owner of an app](https://developer.spotify.com/documentation/web-api/concepts/access-tiers).

## Help and contribute

To report a fault or to change something, see [CONTRIBUTING.md](CONTRIBUTING.md). Never post a client
secret, your data or your list of songs.

Segue is free software under the [MIT licence](LICENSE).
