# Segue: move a Spotify library to YouTube Music

Date: 2026-12-22
Status: approved by the project owner on 2026-12-22, including the 10-day length
Working name: Segue, a musical term for moving into the next piece without a gap. See "Name" under Constraints.

Items marked **(proposed)** were filled in by Claude and approved with the document. Everything else is the owner's decision or a checked fact.

## 1. Intent

The owner is moving from Spotify to YouTube Music and will then cancel the Spotify subscription. They have about 1,000 tracks and do not want to lose liked songs or playlists. They also want the tool to be open source, so other people making the same move can use it.

Success looks like this:

- Every liked song and playlist entry is either on YouTube Music or on a visible list that says why it is not.
- Nobody is surprised by a limit. The app says how many days the move takes before it starts.
- A stranger can set it up from the README without help.

## 2. Goals and non-goals

### Release 1

- Move liked songs and playlists.
- Sign in with Google for both services: on Spotify's own login page, and on Google's consent screen.
- List every failed track with its reason and a way to retry. A failed track never stops the job.
- Collect matches that score below 0.80 for manual review. For videos that are not on the artist's own channel, the owner raised this to 0.90 after the trial.
- Survive restarts, network drops and used-up daily limits without duplicates or losses.
- Give the user a downloadable copy of their Spotify library as soon as it has been read **(proposed)**.
- Give the user a by-hand list for albums, podcasts, followed artists and anything the API cannot move **(proposed)**.

### Later **(proposed)**

- Follow artists automatically. Each one costs a search and a write.
- Read the Spotify data export, for people without Premium.
- Move existing YouTube likes back above the imported ones. This needs two writes per existing like and is the only feature that would remove anything from the user's account.
- Other sign-in methods.

### Non-goals

- A hosted version. Everyone runs their own copy with their own keys.
- Ongoing sync, or moving from YouTube Music to Spotify.
- Downloading audio.

### Anti-goals

These would make the project a failure even if it technically worked:

- A track disappears without being reported.
- The app looks stuck when it is only waiting for tomorrow's allowance.
- The interface looks like a generic generated dashboard.

## 3. Constraints

### YouTube Data API

| Fact | Effect on the design |
|---|---|
| 100 searches a day, in their own allowance | About 84 new songs a day: near the limit YouTube refuses some searches, which count too, and about 1 song in 10 needs a second search. This is what sets the length of the move. |
| 10,000 units a day for everything else. A like, a new playlist and a playlist entry cost 50 each. Reading 50 items costs 1. | With 200 units kept for reads, 196 writes a day. |
| Allowances reset at midnight Pacific Time | Show the reset in the user's local time. |
| No way to save an album or podcast was found in the API | Goes on the by-hand list. |
| Undocumented APIs and scraping are forbidden | Matching uses official search only. |
| Automated likes need "prior specific and express consent" | The start button states exactly what will be added, and to which account. |
| One Google Cloud project per app; extra projects to gain quota are forbidden | The app never offers to use a second project. |
| Stored API data must be deleted or refreshed after 30 days | Refresh older match data, and delete it when the move is finished. |
| The app must show a privacy policy and link YouTube's Terms of Service | Both are in the footer of every screen. |

Sources: [quota costs](https://developers.google.com/youtube/v3/determine_quota_cost), [developer policies](https://developers.google.com/youtube/terms/developer-policies).

### Google sign-in

Google's [Personal mode](https://support.google.com/cloud/answer/15549945) suits this project. It needs no verification, shows no "unverified app" warning, and avoids the 7-day sign-in expiry of Testing mode. Only the Google account that created the project can sign in. The choice is permanent for that project.

If Personal mode does not work with the YouTube scope, the fallback is Testing mode, where the user signs in again every 7 days.

### Spotify

- The [app's owner needs Premium](https://developer.spotify.com/documentation/web-api/concepts/access-tiers).
- Redirects must use `127.0.0.1`. `localhost` is rejected.
- Playlist contents come from `GET /playlists/{id}/items`. The older `/tracks` path was removed in 2026.
- [Spotify's policy](https://developer.spotify.com/policy) allows people to transfer their own data and their own playlists. Playlists made by Spotify or by other people are therefore listed but not moved **(proposed)**.
- Spotify metadata must be shown with the Spotify logo, and album art must not be altered.

### Name

Both brands restrict names. YouTube forbids "YT" and similar in an app's name, and Spotify forbids names that sound like its own. The original name, `spot2ytm`, breaks both rules. "Segue" is a placeholder, and the owner has the final say.

## 4. Approaches

### Signing in to YouTube Music

| Approach | Trade-off |
|---|---|
| Browser helper that passes the user's session to the app | No daily limits. Needs an extension and relies on an unofficial API. |
| **Official YouTube Data API: picked by the owner** | A real Google sign-in and a documented API. Limited to about 85 songs a day. |
| Unofficial TV sign-in | No daily limits known. Relies on one contributor's unmerged patch. |

### Finding each song on YouTube

The owner's choice of the official API leaves this question open.

| Approach | Trade-off |
|---|---|
| **Official search (proposed)** | Follows YouTube's rules. 1,000 songs take about 12 days. |
| Signed-out YouTube Music search | Fast, and worked in a test of 20 songs. It is undocumented, so it breaks YouTube's rules and could cost users their API access. |
| Odesli link lookup | Ruled out. Its public API now returns `PUBLIC_API_ACCESS_DEPRECATED`. |

### Running the work

| Approach | Trade-off |
|---|---|
| **One worker inside the web app, with its state in SQLite (proposed)** | One container and nothing else to run. Handles one move at a time, which is all a personal tool needs. |
| Separate job queue (Celery or ARQ) | Built for parallel work. The daily limits leave nothing to run in parallel. |

## 5. How a move works

1. **Read Spotify.** Save liked songs and the user's playlists locally, with order and dates. If Spotify becomes unavailable later, the move carries on from this copy.
2. **Read YouTube.** Load existing playlists, and ask before each like whether the video is already liked, so nothing is added twice. YouTube's list of liked videos cannot be used for this: on a real account it stopped at 968 of 2,636.
3. **Choose** what to move.
4. **Test with 5 songs.** See below.
5. **Each day:** make up to 100 searches, score the results, and write up to 196 likes and playlist entries. Then wait for the reset.
6. **Final check.** Read Spotify once more and add anything new to the plan. Songs removed from Spotify in the meantime are ignored. When the plan is empty, read YouTube again and compare it with the saved library. A song is only missing if two answers of YouTube, five seconds apart, both leave it out. If Spotify can no longer be read, skip that part and say so **(proposed)**. Once a check has read all of Spotify, the user may cancel it: a later check that cannot read it any more keeps that result and says when it was.
7. **Clean up.** Revoke the Google sign-in and delete stored tokens and YouTube data.

### Song by song (proposed)

The app finishes one song before starting the next: find it, like it, and add it to each of its playlists. A song counts as moved when all of those are done. Playlists therefore fill up gradually.

Liked songs go first, oldest to newest, then songs that are only in playlists. The user can instead pick playlists whose songs should go first.

### The 5-song test (proposed)

- It runs after the user has chosen what to move, and has its own consent button: "Like 5 songs on YouTube".
- It uses the first 5 songs of the plan, and they count towards the move. If only playlists were chosen, it creates the first playlist with 5 songs.
- The app then asks whether the songs appeared in YouTube Music. The full move can start only after a yes. After a no, the app shows what to check and offers to test again.

### How long it takes

| Library | Days |
|---|---|
| 300 songs, all liked, plus 200 playlist entries | 4 |
| 1,000 songs, all liked | 12 |
| 1,000 songs, all liked, plus 600 playlist entries | 12 |
| 1,000 songs, all liked, plus 1,500 playlist entries | 13 |

These estimates assume a second search for 1 song in 10 and 92 successful searches a day, as in the trial. A search returns up to 50 videos, and every result is compared with all unmatched songs, so a single search can settle several and make the move shorter.

If the day's writes run out first, the app keeps searching for songs further down the plan until the day's searches are used too. Without this, songs in many playlists would waste searches and add a day.

The app must run at some point each day. If it was closed when the allowance reset, it continues when reopened. Unused allowance does not carry over.

### Order

- **Likes:** written oldest first, so the newest Spotify like ends up on top. Imported likes land above existing YouTube likes. A track approved or retried late lands nearer the top.
- **New playlists:** order is exact. The API accepts a position, so late tracks go into their correct place.
- **Existing playlists:** missing songs are added at the end, in Spotify order. The songs already there are not moved.

## 6. Matching

Each unique Spotify track is matched once and reused across lists. Songs are searched in the order they will be written.

**Search, artist first:** the first search is the cleaned title, the first artist and the phrase "Provided to YouTube by" in quotes. YouTube puts that phrase in the description of every song it publishes for an artist, so the results are almost only official uploads. If nothing is accepted, a second search uses the title and artist alone, and the best results of both go to review if there is still no match. Both are restricted to videos in the Music category, 50 results.

An artist's own song list cannot be read: YouTube answers "not found" for the upload lists of Topic channels.

One extra unit per search fetches durations, regional availability and descriptions for those 50.

**Cleaning:** remove "feat.", remaster notes, "Official Video", "Lyrics" and similar from both sides. Remove the artist's name from the video title.

**Score:** title 0.45, artist 0.35, duration 0.20, as in the original specification. YouTube search has no artist field, so the artist is compared with the channel name (without "- Topic", "VEVO" or "Official") and with names in the video title. On Topic channels, the description lists the artists, and only those names count.

**Ties:** among results scoring 0.80 or higher, only those within 0.10 of the best of them compete. Of those, prefer "Artist - Topic" channels, then the artist's official channel, then others; then the higher score. Topic channels carry the album version of a song, but a clearly better match from another channel still wins.

| Result | What happens |
|---|---|
| 0.80 or higher, on a Topic channel or the artist's own channel | Accepted |
| 0.90 or higher, on any other channel | Accepted |
| 0.80 to 0.90, on any other channel | Goes to review |
| Below 0.80 | Goes to review with the top 5 results |
| Karaoke, live, remix, cover, sped-up or similar wording on one side only, or a different part number ("Interlude I" and "Interlude II") | Goes to review, whatever the score |
| No results | Goes to review with a field to paste a YouTube link |
| Local file or podcast episode | Goes on the by-hand list without using a search |

Review never blocks the move. The user can do it at any point or leave it all to the end.

The earlier 20-song test used YouTube Music's own search, which returns clean song data. Official results are messier. The trial (section 11) led to the artist-first search, the artist names from descriptions and the 0.90 cut-off for other channels.

## 7. Failures and recovery

| Failure | Response |
|---|---|
| Rate limit, timeout or server error | Retry after 2, 4, 8, 16 and 32 seconds, then mark as failed |
| No connection | Keep the song, give the allowance back, try again every few minutes. Not a failure. |
| Daily allowance used up | Wait for the reset. Not a failure. YouTube reports the end of the day's searches like a short overload (429), and refuses only some at first, so the app waits 1, 2, 4 and 8 minutes before it believes it. |
| Sign-in expired or revoked | Pause and ask the user to sign in again |
| Video removed, blocked, or rating disabled | Mark as failed and offer "Choose another match" |
| Playlist full or deleted | Mark the remaining entries as failed and name the playlist |
| 10 failures in a row with the same cause | Pause and show the cause, because failed calls also use up the allowance |

Failed tracks stay on one list with a plain reason, a Retry button for each and "Retry all". Everything else carries on.

### No duplicates, no losses

Every write is a database row that moves through `waiting`, `sending` and `done` or `failed`. It is saved as `sending` before the call. After a crash, rows left in `sending` are handled by type:

- **Like:** send again. Liking twice has no extra effect.
- **Playlist entry:** ask YouTube whether the playlist already contains the video (1 unit), and send only if the entry is missing.
- **New playlist:** look for a short reference code that the app puts in the playlist description, and create it only if none is found.

Allowance is recorded before each call, so a crash can only over-count usage. "No connection" means that no connection could be opened, so nothing can have reached YouTube. If one broke later, the call may have arrived: it counts, and a write is looked up before it is sent again.

### Playlists that already exist

If a YouTube playlist has the same name, the user chooses per playlist: "Add missing songs to it" (the default, from the original specification) or "Make a new playlist". Two Spotify playlists with the same name are never merged. Only the first can use the existing one, and the other gets a new playlist.

Songs that appear twice in a Spotify playlist are kept twice in a new playlist if YouTube accepts it. YouTube accepted a repeat in the trial, but it also documents a `videoAlreadyInPlaylist` error. If a repeat is refused, the final report counts it as already there.

## 8. Architecture

One Docker container runs the API, the worker and the built frontend at `http://127.0.0.1:8321`. `docker compose up` is the only command.

| Part | Choice |
|---|---|
| Backend | Python 3.12+, FastAPI |
| Worker | One asyncio task in the same process |
| Storage | SQLite through SQLAlchemy, with Alembic migrations |
| Matching | rapidfuzz |
| Frontend | React, Vite, TypeScript |
| Live updates | Server-sent events |

The stack follows the original specification, minus the external job queue.

### Modules

| Module | Job |
|---|---|
| `sources/` | Reads a library. Release 1 has `spotify`. |
| `targets/` | Searches and writes. States its own limits and what it cannot do. Release 1 has `youtube`. |
| `matching/` | Cleaning, scoring and version rules. Pure functions with no network access. |
| `planner/` | Turns a library into ordered writes and a day-by-day estimate |
| `allowance/` | Tracks daily usage and the next reset |
| `worker/` | Runs the plan and handles failures and recovery |
| `api/` | HTTP endpoints and events |

New sign-in methods or services are added as new sources or targets. The UI reads its limits from the target, so no limit is written into the frontend.

### Data

| Table | Holds |
|---|---|
| `connections` | Service, encrypted credentials, account name, status |
| `migration` | State, chosen lists, song order, test result, start time |
| `source_tracks` | Spotify ID, title, artists, album, duration |
| `source_lists` | Liked songs or a playlist, its name, and its target playlist |
| `list_entries` | Which track is in which list, at which position, and when it was added |
| `matches` | Track, state, video ID, score, decided by the app or the user, last checked |
| `candidates` | Top results for tracks in review |
| `by_hand_items` | Albums, podcasts, artists and playlists the user has to add, with a link and a done mark |
| `writes` | Type, track, list, order, state, attempts, last error |
| `allowance_days` | Pacific date, searches used, units used |

### Endpoints

| Endpoint | Purpose |
|---|---|
| `POST /api/connect/{service}` and `GET /api/connect/{service}/callback` | Sign in |
| `GET /api/library` | Lists and counts to choose from |
| `GET /api/library/export` | Download the saved library as JSON or CSV |
| `POST /api/plan` | Estimate days for a selection |
| `GET /api/limits` | Current limits, usage and next reset |
| `POST /api/migration/test`, `/start`, `/pause`, `/resume` | Control the move |
| `GET /api/migration/events` | Live progress |
| `GET /api/review` and `POST /api/review/{track_id}` | Review matches |
| `GET /api/failures` and `POST /api/failures/retry` | Failed tracks |
| `GET /api/by-hand` and `POST /api/by-hand/{item_id}` | The by-hand list, and marking items done |
| `POST /api/finish` | Revoke access and delete stored data |

### Security

- The server listens on `127.0.0.1` only and checks the `Host` header.
- Both sign-ins use PKCE and a `state` check. Spotify needs only a client ID.
- Credentials are encrypted with Fernet. The key is created on first run unless `APP_SECRET_KEY` is set.
- Only scopes in use are requested: `youtube` for Google; `user-library-read`, `playlist-read-private`, `playlist-read-collaborative` and `user-follow-read` for Spotify. The last one is only for listing followed artists on the by-hand list.
- Tokens never appear in logs or error messages.

## 9. Interface

### The idea

A move takes about twelve days, so the main screen has to make waiting understandable. A progress bar stuck at 12% cannot do that.

The main screen is **a record shelf with one board per day**. Each song is a thin spine, and each board holds about 85 of them because of YouTube's daily search limit. The limit becomes the layout: people see what moves today, what moves tomorrow and which day it ends.

Songs that need attention stick up from the shelf, like a record pulled halfway out. This shelf is the one expressive element. Everything around it stays quiet.

Rules for the shelf:

- One spine is one unique song, however many playlists it is in.
- Past boards show the songs handled that day. Future boards show the plan.
- When songs are in many playlists, the daily write limit is reached first and boards hold fewer songs. The text under the shelf then names that limit instead.
- A song that was liked but failed in one playlist sticks up as failed, and its reason names the playlist. Retry sends only the missing part.
- A spine is as wide as its song is long, on one scale for all boards. The last board is therefore visibly part-filled, like a real shelf.
- Moved spines come in three close shades of Petrol, chosen by artist, so songs by one artist stand together. The shade carries no state.
- Today's board is twice as tall as the others. Boards that are only planned have a thinner plank. Past boards older than the last two are low, so that Today stays on the first screen.
- A board carries the local date on which its songs can start. After midnight, the next board is called "Today, from 11:05".
- Pointing at a spine shows its title on the spine, and title, artist and status in the column on the right, in place of the counts.

### Look

| Token | Light | Dark | Used for |
|---|---|---|---|
| Background | `#E6EDEE` | `#10242C` | Page |
| Ink | `#17263A` | `#E3ECED` | Text |
| Petrol | `#0B5A64` | `#5CC0C7` | Moved songs, main buttons |
| Waiting | `#667A84` | `#647D87` | Songs not moved yet, drawn as outlines |
| Marigold | `#F0B429` | `#F5C04A` | Needs review. Fill only, always with an ink outline. |
| Plum | `#8A1C4A` | `#F08BB0` | Failed |

- **Colour:** neither Spotify's green nor YouTube's red is used, so the app does not look official. Text colours meet WCAG AA against the background.
- **State:** never shown by colour alone. Moved is filled, waiting is outlined, review sticks up, and failed sticks up with a notch.
- **Type:** Sofia Sans for text and Sofia Sans Condensed for spines and day labels, because record spines are narrow. The family covers Latin, Cyrillic and Greek, which song titles need. Fonts are bundled, so nothing loads from outside.
- **Layout:** one column in the middle of the page, with text up to 70 characters wide, aligned left inside it. On the main screen and on the page where the accounts are connected, the heading is centred too. The shelf uses the full width.
- **Motion:** a spine slides down into place when its song has moved. Pointing at a spine widens it to show the title. Both are instant when reduced motion is on.
- **Avoid:** card grids, gradients, all-caps labels, large percentage counters, decorative icons.

### Main screen

At the top, a small picture shows what Segue does. While songs are moving, a record rolls over a few dots from the Spotify logo to YouTube Music, again and again, and the line below names the song and the time. Between two days the record lies next to YouTube Music, and the line names the last song that arrived. When reduced motion is on, the record lies halfway instead of rolling. The picture uses YouTube's own icon with the words "YouTube Music", because Google offers no icon of YouTube Music for other apps. It is a link, as Google asks. The picture, the heading and the line below it are centred.

```
Segue                                            Needs you (7)   Settings

                 Spotify  · · · ◉ · · ·  YouTube Music
                 16:41:55  Moving "Song title" — Artist

                       Today's songs are moving.
       244 of 1,000 songs moved. Expected to finish on Sat 2 Jan.

                        '              '
Tue 22 Dec    ||||||||||||||||||||||||||||||||||||||||||||||||||  82 moved
                                                                  2 to review

Wed 23 Dec    ||||||||||||||||||||||||||||||||||||||||||||||||||  84 moved

                   '   '         '            v    v
Today         ||||||||||||||||||||||||||||||||||||||||||||||||||  78 moved
                                                                  3 to review
                                                                  2 failed

Fri 25 Dec    ::::::::::::::::::::::::::::::::::::::::::::::::::  84 waiting

Why about 84 a day?  YouTube lets each person search 100 times a day, and some songs need two searches.

Show as a list                          Pause
```

On a phone each board still holds about 85 spines at about 3 px each, and tapping a board opens it as a list. Every screen works by keyboard, and "Show as a list" gives the same information as a table.

### Needs you

```
Needs you

To review (5)
  Layla - Acoustic; Live at MTV Unplugged     Eric Clapton      4:46
  ( ) Layla (Acoustic Live)       Eric Clapton - Topic          4:50
  ( ) Layla (Unplugged)           Warner Records                4:38
  ( ) Paste a YouTube link
  [Use this match]   Skip this song

Could not be moved (2)
  Song title      The video was removed.          Choose another match
  Song title      YouTube did not respond.        Retry
                                                  Retry all
```

### Screens

1. **Set up.** Connect Spotify, then connect Google. Each step shows the exact values to copy.
2. **Choose what to move.** Liked songs and playlists, with the estimate updating as the selection changes.
3. **Test with 5 songs.** Its own consent button, then "Did they appear in YouTube Music?"
4. **Before you start.** The limits that apply, then the main consent button.
5. **Shelf.** The main screen during the move.
6. **Needs you.** Review and failures.
7. **Move by hand.** Albums, podcasts, artists and playlists the API cannot move, each with a link to a YouTube Music search.
8. **Finished.** Results of the final check, remaining tracks and "Remove access and data".

## 10. Restrictions shown in the interface

Each restriction appears where it affects a decision, not on a separate help page. Numbers come from `/api/limits` and the plan. The ones below are examples.

| Restriction | Where | Text |
|---|---|---|
| Length of the move | Choose, Before you start | "This will take about 12 days. YouTube lets each person search 100 times a day, and some songs need two searches, so about 84 songs move each day." |
| Daily writes | Before you start | "YouTube also allows about 196 likes and playlist additions a day." |
| Waiting | Shelf | "Today's songs are done. The next 84 start at 11:00." |
| App must run daily | Before you start, Shelf | "Open Segue once a day. If you miss a day, the move takes a day longer." |
| Albums and podcasts | Choose | "YouTube doesn't let apps save albums or podcasts. You'll get a list with links so you can add them yourself." |
| Other people's playlists | Choose, next to each one | "Made by Spotify, so it can't be moved." or "Made by someone else, so it can't be moved." |
| Spotify Premium | Set up, Shelf | "Keep Spotify Premium until the final check is done." |
| Google account | Set up | "Sign in with the Google account that created the project. Other accounts won't work." |
| Shared likes | Before you start | "Likes are shared with YouTube. These songs will also appear in your YouTube liked videos and can affect your recommendations." |
| Changes during the move | Before you start | "Songs you add on Spotify during the move are picked up at the end." |
| Order | Needs you | "Songs you approve now will appear nearer the top of your likes." |
| No bulk undo | Before you start | "Segue can't undo this in one go. Check your 5 test songs before you continue." |
| Large lists | Choose, above 5,000 songs | "YouTube Music may only show the newest 5,000 songs in a list." |
| More allowance | Settings | "Don't create a second Google project to get more searches. YouTube's rules forbid it." |

The consent button states the action and names the connected account: "Like 995 songs, create 10 playlists and add songs to 2 existing ones on [account name]". The 5 test songs are already done by then.

## 11. Prove before building

These checks use throwaway code and the owner's own keys. They run in this order. A failed like or playlist check stops the project until the sign-in choice is revisited.

| Check | Passes when | If it fails |
|---|---|---|
| Personal mode accepts the YouTube scope and a `127.0.0.1` redirect | Sign-in works, and still works after 8 days | Use Testing mode with weekly sign-in |
| A like through the API appears in YouTube Music's Liked Music | It works for a Topic track and a music video, newest first | Stop and return to the sign-in choice |
| A playlist made through the API appears in YouTube Music | Songs play, and position is respected | Stop and return to the sign-in choice |
| Official search finds the owner's songs | Of 100 real liked songs, at least 80 are accepted and at most 1 of those is wrong | Adjust scoring, then ask the owner before continuing |
| Allowance costs match the documentation | Usage in Google Cloud agrees with the app's count | Correct the numbers |

The 8-day check runs in the background and does not hold up the build.

Results are in [trial-results.md](../../trial-results.md). The first four checks were run on 2026-12-23. After the search check, the owner approved the changes in section 6 and the start of the build.

## 12. Testing

- **Matching:** a table of real titles with expected results, including Turkish, Japanese, live, remix and karaoke cases.
- **Recovery:** stop the worker before and after every write against a fake YouTube, restart it, and confirm that nothing is duplicated or lost.
- **Allowance:** resets across daylight-saving changes, missed days and early quota errors.
- **Failures:** every row of the table in section 7.
- **Interface:** full move in a browser against fake services, plus keyboard, phone width, dark mode and reduced motion.
- **Automated tests never call the real services.**

## 13. Open source

- MIT licence.
- README with screenshots for creating the Spotify app and the Google project, written for people who have never opened either console.
- No keys in the repository. YouTube's policy forbids publishing them.
- A privacy page: data stays on the user's computer, and access can be revoked.
- `CONTRIBUTING.md` explains how to add a source or target.

## 14. Left to the builder

- Exact cleaning patterns and the list of version words.
- File layout inside each module, and library choices not named here.
- Spacing, type sizes and the drawing of the spines, within section 9.
- Wording of messages not listed in section 10, in the same plain style.
