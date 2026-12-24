# Segue Release 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A self-hosted app that moves a person's Spotify likes and playlists to YouTube Music through the official YouTube API, over several days, without losing or duplicating anything.

**Architecture:** One FastAPI process serves the API, the built React app and a single background worker. All state is in SQLite, and every write to YouTube is a database row that survives a crash. Spotify and YouTube sit behind `Source` and `Target` interfaces, and the YouTube adapter charges the daily allowance before each request.

**Tech Stack:** Python 3.13 (3.12 minimum), FastAPI, SQLAlchemy, Alembic, httpx, rapidfuzz, cryptography; React 19, TypeScript, Vite, TanStack Query, React Router; pytest, Vitest, Playwright; Docker.

**Spec:** [2026-12-22-spotify-to-youtube-music-design.md](../specs/2026-12-22-spotify-to-youtube-music-design.md)

## Global Constraints

- YouTube limits: 100 searches a day; 10,000 units a day for everything else; a write costs 50 and a read 1; 200 units are reserved for reads, leaving 196 writes a day. Days start at midnight `America/Los_Angeles`.
- These numbers live only in `targets/youtube.py`. The frontend gets them from `/api/limits`.
- Official YouTube Data API only. No `ytmusicapi`, no scraping, no second Google project.
- Score weights: title 0.45, artist 0.35, duration 0.20. Accept at 0.80 or higher on a Topic channel or the artist's own channel, and at 0.90 or higher on any other channel.
- Each song gets one artist-first search. A second, plain search follows only when nothing was accepted. Estimates assume a second search for every 10th song.
- The app is always opened at `http://127.0.0.1:8321`. Never use `localhost` in a redirect address.
- Redirect addresses: `http://127.0.0.1:8321/api/connect/spotify/callback` and `http://127.0.0.1:8321/api/connect/youtube/callback`.
- Scopes: Google `https://www.googleapis.com/auth/youtube`; Spotify `user-library-read playlist-read-private playlist-read-collaborative user-follow-read`.
- No keys, tokens or personal library data in the repository, logs or error messages.
- Automated tests never contact Spotify or YouTube.
- Interface text is plain, sentence case and specific. Text listed in section 10 of the spec is used word for word, with numbers filled in from the API.
- No Spotify green, YouTube red, card grids, gradients, all-caps labels, large percentage counters or decorative icons.
- Test lists below give each test's name and the result it must prove. Write the body to match.
- Backend commands run from `backend/` with `uv run`. Frontend commands run from `frontend/` with `npm`.

## Review Focus

Inputs the spec implies but does not describe. Each has a test in the task named.

1. **The Google account has no YouTube channel.** Connecting should explain how to create one, not fail on the first like (Task 6).
2. **Two Spotify tracks match the same video**, such as a single and its album version. The second is "already there", not a failure or a loss (Task 10).
3. **The computer sleeps past the reset.** The move continues within a minute of waking (Task 10).
4. **A title made only of words the cleaner removes**, such as "Video" or "Lyrics". It must still be searched and matched (Task 2).
5. **A playlist name YouTube rejects**: over 150 characters, containing `<` or `>`, or empty (Task 8).

## File Map

```
segue/
  trial/                     throwaway checks (Tasks 1 and 3)
  backend/
    segue/
      main.py                create_app()
      config.py  db.py  models.py  crypto.py  guard.py  errors.py  clock.py
      signin.py              PKCE sign-in and token refresh for both services
      library.py             saving a read library, by-hand items, export
      sources/               base.py  spotify.py
      targets/               base.py  youtube.py
      matching/              clean.py  score.py  choose.py
      planner/               order.py  estimate.py  writes.py
      allowance/             ledger.py
      worker/                runner.py  recovery.py  finish.py  events.py  status.py
      api/                   connect.py  library.py  migration.py  attention.py
    migrations/
    tests/                   mirrors segue/, plus fakes/ and e2e_app.py
  frontend/
    src/                     api/  copy/  shelf/  screens/  ui/  styles/
    e2e/
  Dockerfile  docker-compose.yml  README.md  CONTRIBUTING.md  LICENSE
```

---

# Part 1: Prove it works

Tasks 1 and 3 need the owner's own accounts. **Stop and report after each.** Do not start Part 2 until both have passed. (On 2026-12-23 the owner approved starting Part 2 with the two extra matching rules. A check on unseen songs follows; more than one wrong match stops the work.)

### Task 1: Repository and the write trial

**Files:**
- Create: `.gitignore`, `trial/pyproject.toml`, `trial/common.py`, `trial/signin.py`, `trial/writes.py`, `docs/trial-results.md`

**Interfaces:**
- Produces: `trial/out/google_token.json` and `trial/out/spotify_token.json` (ignored by git), and `common.google(method, path, **params)` and `common.spotify(path, **params)`, which send authorised requests and print the running allowance count.

- [ ] **Step 1: Create the repository**

`.gitignore` covers `trial/out/`, `trial/.env`, `data/`, `.venv/`, `node_modules/`, `dist/`, `test-results/`.

```bash
cd ~/projects/segue
git init -b main
git add .gitignore docs && git commit -m "docs: add design and release 1 plan"
git switch -c release-1
```

- [ ] **Step 2: The owner creates the two apps**

1. Spotify developer dashboard: create an app with the Web API and the Spotify redirect address above. Copy the client ID.
2. Google Cloud: create a project, enable "YouTube Data API v3", choose Personal mode, and create a client. Use the YouTube redirect address if the page asks for one. Copy the client ID and secret.
3. Put them in `trial/.env` as `SPOTIFY_CLIENT_ID`, `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`.

Note each page and button name in `docs/trial-results.md`. The README needs them.

- [ ] **Step 3: Write `trial/signin.py`**

It listens on `127.0.0.1:8321`, runs PKCE (S256) with a `state` check for each service, and saves the tokens. Google requests include `access_type=offline` and `prompt=consent`.

Run: `cd trial && uv run signin.py google && uv run signin.py spotify`
Expected: both print the account name.

If Google refuses the redirect path, retry with `http://127.0.0.1:8321`. If Personal mode refuses the scope, use Testing mode. Record which one worked.

- [ ] **Step 4: Write `trial/writes.py`**

1. Search for the owner's 5 newest Spotify likes with `search.list` (`type=video`, `videoCategoryId=10`, `maxResults=50`). Save the responses in `trial/out/`.
2. Pick one result whose channel ends in " - Topic" and one that does not. Use `videos.getRating` to skip any video the owner has already rated.
3. Like the first, wait 2 seconds, like the second.
4. Create a private playlist "Segue trial". Add videos A and B, then C at position 1, then A again.
5. Print the playlist order and the response to the repeated A.

- [ ] **Step 5: The owner checks YouTube Music**

| Question | Needed |
|---|---|
| Are both songs in Liked Music, with the second one on top? | Yes |
| Does this depend on a YouTube Music setting for likes from YouTube? | Record the answer |
| Is "Segue trial" there, in the order A, C, B? | Yes |
| Was the repeated A accepted? | Record the answer |
| Does usage in Google Cloud match the script's count? | Yes, or record the real costs |

- [ ] **Step 6: Clean up and record**

After the owner agrees, `uv run writes.py --undo` removes only the two likes and the playlist this script created. Write results as answers and counts, with no song titles. Set a reminder in the results file to refresh the Google token again after 8 days.

```bash
git add trial docs && git commit -m "chore: add write trial and results"
```

**Gate:** if likes or playlists do not appear in YouTube Music, stop. The sign-in choice has to be made again.

---

### Task 2: Matching

This is real code, not trial code. Task 3 uses it.

**Files:**
- Create: `backend/pyproject.toml`, `backend/segue/__init__.py`, `backend/segue/matching/{__init__,clean,score,choose}.py`
- Test: `backend/tests/matching/test_clean.py`, `test_decide.py`

**Interfaces:**
- Produces:

```python
# matching/score.py
@dataclass(frozen=True)
class Song:   title: str; artists: tuple[str, ...]; duration_s: float
@dataclass(frozen=True)
class Video:  id: str; title: str; channel: str; duration_s: float
@dataclass(frozen=True)
class Scored: video: Video; score: float; version_differs: bool; channel_rank: int  # 0 Topic, 1 artist's own, 2 other
def score(song: Song, video: Video) -> Scored

# matching/clean.py
def fold(text: str) -> str
def clean_title(title: str, artists: Sequence[str] = ()) -> str
def version_words(title: str) -> frozenset[str]
def search_query(song: Song) -> str

# matching/choose.py
ACCEPT = 0.80
@dataclass(frozen=True)
class Decision: accepted: Scored | None; candidates: tuple[Scored, ...]  # best 5 by score
def decide(song: Song, videos: Sequence[Video]) -> Decision
def accept_from_other_search(song: Song, video: Video) -> bool
```

- [ ] **Step 1: Write the failing cleaning tests**

```python
@pytest.mark.parametrize("title,artists,expected", [
    ("Umbrella (feat. JAY-Z)", [], "umbrella"),
    ("Here Comes The Sun - Remastered 2009", [], "here comes the sun"),
    ("Queen – Bohemian Rhapsody (Official Video Remastered)", ["Queen"], "bohemian rhapsody"),
    ("TARKAN - Şımarık (Official Music Video)", ["Tarkan"], "simarik"),
    ("Video", [], "video"),
    ("Lyrics (Official Audio)", [], "lyrics"),
    ("(Official Video)", [], "(official video)"),   # never returns an empty string
])
def test_clean_title(title, artists, expected): assert clean_title(title, artists) == expected

def test_version_words():
    assert version_words("Creep (Live at Glastonbury)") == {"live"}
    assert version_words("Alive") == frozenset()

def test_fold_keeps_japanese_marks(): assert fold("が") != fold("か")

def test_search_query():
    assert search_query(Song("Şımarık (feat. X)", ("Tarkan", "X"), 192)) == "Şımarık Tarkan"
    assert search_query(Song("Video", ("India.Arie",), 244)) == "Video India.Arie"
```

- [ ] **Step 2: Write the failing decision tests**

```python
CASES = [  # title, artists, seconds, video title, channel, seconds, accepted
 ("Umbrella (feat. JAY-Z)", ["Rihanna"], 275, "Umbrella", "Rihanna - Topic", 276, True),
 ("Umbrella (feat. JAY-Z)", ["Rihanna"], 275, "Rihanna - Umbrella (Orange Version) (Official Music Video) ft. JAY-Z", "RihannaVEVO", 254, False),
 ("Bohemian Rhapsody - Remastered 2011", ["Queen"], 354, "Queen – Bohemian Rhapsody (Official Video Remastered)", "Queen Official", 360, True),
 ("Blinding Lights", ["The Weeknd"], 200, "The Weeknd - Blinding Lights (Official Audio)", "TheWeekndVEVO", 202, True),
 ("Şımarık", ["Tarkan"], 192, "Simarik", "Tarkan - Topic", 193, True),
 ("夜に駆ける", ["YOASOBI"], 261, "夜に駆ける", "YOASOBI - Topic", 261, True),
 ("Dancing Queen", ["ABBA"], 230, "Dancing Queen (Karaoke Version)", "Sing King", 231, False),
 ("Creep", ["Radiohead"], 238, "Radiohead - Creep (Live at Glastonbury)", "Radiohead", 240, False),
 ("Strobe", ["deadmau5"], 637, "deadmau5 - Strobe (Club Edit)", "deadmau5", 636, False),
 ("Bad Habit", ["Steve Lacy"], 232, "Steve Lacy - Bad Habit (sped up)", "xyz", 190, False),
 ("Hallelujah", ["Jeff Buckley"], 413, "Hallelujah", "Pentatonix - Topic", 269, False),
 ("Layla - Acoustic; Live at MTV Unplugged", ["Eric Clapton"], 286, "Layla (Acoustic Live)", "Eric Clapton - Topic", 290, False),
 ("Live", ["Some Band"], 200, "Live", "Some Band - Topic", 200, True),
 ("Video", ["India.Arie"], 244, "Video", "India.Arie - Topic", 245, True),
 ("Live Forever", ["Oasis"], 276, "Oasis - Live Forever (Official Video)", "OasisVEVO", 277, True),
]
# test_decision: one Song and one Video per case; (decide(...).accepted is not None) == accepted

def test_topic_channel_wins_over_higher_score():   # Topic at 0.95 beats another upload at 1.0
def test_review_keeps_five_best_candidates():      # 8 poor videos -> 5 candidates, highest first
def test_no_videos():                              # accepted is None and candidates == ()
def test_result_of_another_search_needs_more():    # True only for score >= 0.90 and channel_rank <= 1
```

- [ ] **Step 3: Run them**

Run: `uv run pytest tests/matching -v`
Expected: FAIL, module not found.

- [ ] **Step 4: Implement**

These rules pass every case above in a prototype:

- `fold`: casefold, turn `ı` into `i`, then drop accents from Latin letters only.
- `clean_title`: fold; drop bracketed parts containing official, lyrics, audio, video, visualizer, HD, 4K, MV, remaster, feat, ft, featuring, with or explicit; drop a trailing "- 2011 Remaster" and "ft. …"; drop the artist's name at either end next to a dash. If nothing is left, return the folded original.
- Version words: live, karaoke, remix, acoustic, instrumental, sped up, slowed, cover, edit, demo, unplugged, nightcore, 8d, reaction, tutorial, mashup, acapella, piano version, orchestral version, bass boosted, type beat, reprise, extended, radio mix, lofi, clean (clean version, edited, or a bracket holding only "Clean"). Match whole words; spellings in other languages (en vivo, canlı, akustik, enstrümantal, altyapı ...) map to one canonical word. `version_differs` means the two sets are not equal, or the part numbers disagree: the song has part numbers (1 to 99, or a Roman numeral from II to XX; a single I, V or X only as the last word after another word) and the video's own part numbers (its cleaned title without brackets) are not the same; only when the video has none, a number elsewhere in its title (after a pipe, in a bracket) is accepted; or the video title is the song's plus a part number.
- Title score: the better of `token_sort_ratio` on cleaned titles and on folded originals, with rapidfuzz's `default_process`.
- Artist score: the best over all artists of the ratio to the channel name (without "- Topic", "VEVO", "Official"; also compared with spaces removed), or 1.0 if the artist's name is a whole phrase in the video title.
- Duration score: 1.0 up to 3 seconds apart, falling evenly to 0.0 at 15 seconds.
- On a Topic channel, `Video.credits` (the artists in the description, from `credits_from_description`) decide the artist score and the channel rank; the title and channel name do not. "Release - Topic" with a matching credit has rank 0.
- `decide`: accept a video at 0.80 or higher, or 0.90 (`ACCEPT_OTHER_CHANNEL`) for rank 2, with `version_differs` false. Only videos within `CHANNEL_PREFERENCE_MARGIN` (0.10) of the best of those compete: take the lowest `channel_rank`, then the highest score.
- `artist_search_query`: `search_query` plus `"Provided to YouTube by"`, quotes included.
- `search_query`: the title with bracketed noise and remaster notes removed, plus the first artist. Keep the original letters, including accents.

- [ ] **Step 5: Run again**

Run: `uv run pytest tests/matching -v && uv run ruff check . && uv run mypy segue`
Expected: PASS, no findings.

- [ ] **Step 6: Commit**

```bash
git add backend && git commit -m "feat: match Spotify songs to YouTube videos"
```

---

### Task 3: The search trial

**Files:**
- Create: `trial/search.py`
- Modify: `docs/trial-results.md`

**Interfaces:**
- Consumes: `trial/common.py` from Task 1; `Song`, `Video`, `decide`, `search_query` from Task 2.

- [ ] **Step 1: Write `trial/search.py`**

It takes the owner's 100 newest likes, reuses the 5 saved searches, runs the other 95, fetches durations with `videos.list` (50 IDs a call), and calls `decide`. It saves each response at once, so a rerun never repeats a search. It writes `trial/out/review.csv` with the song, the chosen video link, the score and an empty "wrong?" column.

- [ ] **Step 2: Run it on a day with a full allowance**

Run: `uv run search.py`
Expected: a line such as `accepted 87, review 13, searches used 95`.

- [ ] **Step 3: The owner opens the accepted links and marks wrong ones**

Pass: at least 80 accepted, and at most 1 of those wrong.

- [ ] **Step 4: If it does not pass, adjust the rules once**

Change `matching/`, add each misjudged song to `CASES` in an anonymous form, and run `uv run search.py --offline` on the saved responses. If it still does not pass, stop and ask the owner.

- [ ] **Step 5: Record counts only, and commit**

```bash
git add trial docs backend && git commit -m "chore: record search trial results"
```

**Gate:** Part 2 starts only when the owner has seen both results.

---

# Part 2: The engine

### Task 4: App shell, storage and local-only access

**Files:**
- Create: `backend/segue/{main,config,db,models,crypto,guard,errors,clock}.py`, `backend/alembic.ini`, `backend/migrations/`
- Test: `backend/tests/{conftest,test_db,test_crypto,test_guard}.py`

**Interfaces:**
- Produces:

```python
# config.py    environment prefix SEGUE_, except APP_SECRET_KEY
class Settings(BaseSettings):
    data_dir: Path = Path("data"); port: int = 8321; app_secret_key: str | None = None
    spotify_accounts_url: str = "https://accounts.spotify.com"; spotify_api_url: str = "https://api.spotify.com/v1"
    google_authorize_url: str = "https://accounts.google.com/o/oauth2/v2/auth"; google_oauth_url: str = "https://oauth2.googleapis.com"
    youtube_api_url: str = "https://www.googleapis.com/youtube/v3"
# clock.py
Clock = Callable[[], datetime]      # always aware, UTC
Sleep = Callable[[float], Awaitable[None]]
# db.py
def open_database(path: Path) -> sessionmaker[Session]   # runs migrations, WAL mode, foreign keys on
# crypto.py
class Vault:  def __init__(self, settings: Settings); def seal(self, data: dict) -> bytes; def open(self, blob: bytes) -> dict
# main.py
def create_app(settings: Settings, *, clock: Clock = utc_now, sleep: Sleep = asyncio.sleep, http: httpx.AsyncClient | None = None) -> FastAPI
# errors.py
ErrorKind = Literal["busy", "allowance", "signed_out", "no_channel", "video_removed", "rating_disabled", "playlist_full", "playlist_gone", "already_there", "not_found_at_check", "unknown"]
class ServiceError(Exception): kind: ErrorKind; message: str
```

Tables, in `models.py`:

| Class | Columns |
|---|---|
| `Connection` | `service` PK, `client_id`, `sealed` (secret and tokens), `account_id`, `account_name`, `status` connected/expired, `updated_at` |
| `Migration` | `id`=1, `state`, `pause_reason`, `test_passed`, `first_lists` JSON, `country`, `started_at`, `finished_at`, `report` JSON |
| `Track` | `id`, `spotify_id` unique, `title`, `artists` JSON, `album`, `duration_ms`, `handled_on` date null |
| `SourceList` | `id`, `kind` liked/playlist, `spotify_id` unique, `name`, `description`, `movable` yes/made_by_spotify/made_by_other, `selected`, `mode` new/append, `target_id` null, `ref_code` |
| `Entry` | `id`, `list_id`, `position`, `track_id`, `occurrence`, `added_at`; unique (`list_id`, `position`) |
| `Match` | `track_id` PK, `state` waiting/matched/review/skipped/failed, `searches_done` 0/1/2, `video_id`, `score`, `decided_by` app/user, `error_kind`, `checked_at` |
| `Candidate` | PK (`track_id`, `rank`), `video_id`, `title`, `channel`, `duration_s`, `score`, `fetched_at` |
| `ByHandItem` | `id`, `key` unique, `kind` album/podcast/artist/playlist/song/episode, `name`, `detail`, `url`, `done` |
| `Write` | `id`, `key` unique, `kind` playlist/like/entry, `track_id`, `list_id`, `entry_id`, `state` waiting/sending/done/failed/already_there, `attempts`, `error_kind`, `done_on` |
| `AllowanceDay` | `day` PK, `searches`, `write_units`, `read_units`, `searches_spent`, `units_spent` |

`Migration.state` is one of `choosing`, `testing`, `test_check`, `ready`, `running`, `paused`, `checking`, `finished`. Resuming returns to `testing` if `test_passed` is false, and otherwise to `running`. Database sessions are synchronous, short, and never held across an `await`.

- [ ] **Step 1: Write the failing tests**

```python
def test_migrations_match_models(tmp_path)          # alembic autogenerate finds no difference
def test_data_survives_reopen(tmp_path)
def test_vault_round_trip_and_key_file(tmp_path):   # key file created with mode 0o600; blob does not contain the secret
def test_vault_uses_app_secret_key(tmp_path)        # no key file written when the setting is present
@pytest.mark.parametrize("host,status", [("127.0.0.1:8321", 200), ("localhost:8321", 307), ("evil.example", 400)])
def test_host(host, status)                         # a two-line app wrapped in guard(); localhost redirects to 127.0.0.1
def test_post_from_another_site_is_refused()        # Origin: https://evil.example -> 403; same origin -> 200
```

- [ ] **Step 2: Run them.** `uv run pytest tests/test_db.py tests/test_crypto.py tests/test_guard.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement the files above.** `guard.py` provides `guard(app, port) -> ASGIApp`. `GET /api/health` returns `{"ok": true}`.
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: add app shell, storage and local-only access"`

---

### Task 5: Daily allowance

**Files:**
- Create: `backend/segue/targets/base.py`, `backend/segue/allowance/ledger.py`
- Test: `backend/tests/allowance/test_ledger.py`

**Interfaces:**
- Consumes: `ServiceError`, `Clock`, `AllowanceDay`.
- Produces:

```python
# targets/base.py
@dataclass(frozen=True)
class Limits:
    searches_per_day: int; units_per_day: int; units_for_reads: int; write_cost: int; read_cost: int; timezone: str; list_size: int
    @property
    def writes_per_day(self) -> int
# allowance/ledger.py
Bucket = Literal["searches", "units"]
class Allowance:
    def __init__(self, sessions, limits: Limits, clock: Clock)
    def take_search(self) -> None      # each take_* commits before returning,
    def take_read(self) -> None        # and raises ServiceError("allowance") when nothing is left
    def take_write(self) -> None
    def mark_spent(self, bucket: Bucket) -> None
    def searches_left(self) -> int
    def writes_left(self) -> int
    def today(self) -> date            # Pacific date
    def day_start(self, day: date) -> datetime
    def next_reset(self) -> datetime   # both in UTC
```

- [ ] **Step 1: Write the failing tests** with `Limits(100, 10_000, 200, 50, 1, "America/Los_Angeles", 5_000)`

```python
def test_196_writes_then_stop(): ...        # 197th take_write raises kind "allowance"; 200 reads still succeed after it
def test_100_searches_then_stop(): ...
def test_new_day_starts_full(): ...
def test_unused_allowance_does_not_carry_over(): ...
def test_charge_survives_restart(): ...     # take 3, build a new Allowance on the same file, 193 left
def test_mark_spent_stops_until_reset(): ...
@pytest.mark.parametrize("now,reset", [
    ("2026-12-23T07:59Z", "2026-12-23T08:00Z"),
    ("2027-03-14T07:30Z", "2027-03-14T08:00Z"),   # clocks change later that day
    ("2027-03-14T12:00Z", "2027-03-15T07:00Z"),
    ("2027-11-07T12:00Z", "2027-11-08T08:00Z"),
])
def test_next_reset(now, reset): ...
```

- [ ] **Step 2: Run.** `uv run pytest tests/allowance -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Writes stop when `write_units` would pass `units_per_day - units_for_reads`. Any charge stops when the total would pass `units_per_day`.
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: track the daily YouTube allowance"`

---

### Task 6: Signing in

**Files:**
- Create: `backend/segue/signin.py`, `backend/segue/api/connect.py`, `backend/tests/fakes/{__init__,spotify,youtube}.py`
- Test: `backend/tests/test_signin.py`

**Interfaces:**
- Consumes: `Settings`, `Vault`, `Connection`, `ServiceError`.
- Produces:

```python
Service = Literal["spotify", "youtube"]
class SignIns:
    def __init__(self, settings, sessions, vault, http, clock)
    def begin(self, service: Service, client_id: str, client_secret: str | None) -> str      # address to open
    async def finish(self, service: Service, state: str, code: str) -> None                  # saves the account name
    async def token(self, service: Service) -> str     # refreshes 60 s before expiry; ServiceError("signed_out")
    async def revoke(self, service: Service) -> None   # Google: POST {google_oauth_url}/revoke, then delete the row
```

- `POST /api/connect/{service}` with `{client_id, client_secret?}` returns `{open: url}`.
- `GET /api/connect/{service}/callback` redirects to `/setup`, or to `/setup?problem={code}`.
- `GET /api/connections` returns service, account name and status. It never returns credentials.
- `tests/fakes/` hold in-memory ASGI apps, `FakeSpotify` and `FakeYouTube`. Later tasks extend them. Both have sign-in pages that approve at once, record every request, and can queue error responses.

- [ ] **Step 1: Write the failing tests**

```python
async def test_spotify_sign_in_without_secret(): ...     # PKCE S256; exact redirect address and scopes; account name saved
async def test_google_sign_in(): ...                     # access_type=offline, prompt=consent, youtube scope only
async def test_wrong_or_reused_state_is_refused(): ...   # problem=expired_link, no token request sent
async def test_state_expires_after_10_minutes(): ...
async def test_token_refreshes_and_keeps_old_refresh_token(): ...
async def test_invalid_grant_marks_connection_expired(): ...       # raises kind "signed_out"
async def test_google_account_without_a_channel(): ...   # channels.list has no items -> problem=no_channel, nothing saved
async def test_secrets_never_logged(caplog): ...
```

- [ ] **Step 2: Run.** `uv run pytest tests/test_signin.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Use the redirect form and client type that worked in `docs/trial-results.md`. Pending sign-ins stay in memory. Account names come from `GET /me` and from `channels.list?mine=true&part=snippet`.
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: sign in to Spotify and Google"`

---

### Task 7: Reading the Spotify library

**Files:**
- Create: `backend/segue/sources/{base,spotify}.py`, `backend/segue/library.py`, `backend/segue/api/library.py`
- Test: `backend/tests/sources/test_spotify.py`, `backend/tests/test_library.py`

**Interfaces:**
- Consumes: `SignIns.token`, `FakeSpotify`.
- Produces:

```python
# sources/base.py
@dataclass(frozen=True)
class SourceSong:  spotify_id: str; title: str; artists: tuple[str, ...]; album: str; duration_ms: int; added_at: datetime | None
@dataclass(frozen=True)
class ReadList:    kind: Literal["liked", "playlist"]; spotify_id: str; name: str; description: str; movable: str; songs: tuple[SourceSong, ...]
@dataclass(frozen=True)
class ByHand:      kind: str; name: str; detail: str; key: str
@dataclass(frozen=True)
class Library:     lists: tuple[ReadList, ...]; by_hand: tuple[ByHand, ...]
class Source(Protocol):
    async def read(self, progress: Callable[[str], None]) -> Library
# library.py
def save_library(sessions, library: Library) -> int     # number of new entries; safe to call again
def export_json(sessions) -> dict
def export_csv(sessions) -> str                         # list, position, title, artists, album, spotify_id, added_at
```

- [ ] **Step 1: Write the failing source tests**

```python
async def test_likes_are_stored_oldest_first(): ...
async def test_reads_every_page(): ...                  # 120 likes at limit 50; a 230-song playlist at limit 100
async def test_playlist_songs_come_from_item_field(): ...
async def test_null_item_goes_to_by_hand(): ...         # kind "song", detail names the playlist; progress reports "1 entry in Road trip is no longer on Spotify"
async def test_unmovable_playlists_go_to_by_hand(): ... # one item each, kind "playlist"
async def test_local_files_and_episodes_go_to_by_hand(): ...
async def test_playlist_ownership(): ...                # own -> yes; owner "spotify" -> made_by_spotify; else made_by_other
async def test_other_peoples_playlists_are_not_opened(): ...
async def test_albums_podcasts_and_artists_are_by_hand(): ...
async def test_waits_for_retry_after_on_429(): ...
```

- [ ] **Step 2: Write the failing library tests**

```python
def test_same_song_in_three_lists_is_one_track(): ...
def test_repeated_song_in_playlist_keeps_both_entries(): ...     # occurrence 1 and 2
def test_saving_twice_adds_nothing(): ...
def test_second_read_adds_new_songs_at_the_end(): ...            # existing positions unchanged
def test_second_read_ignores_removals(): ...
def test_by_hand_links_search_youtube_music(): ...               # https://music.youtube.com/search?q=Rumours%20Fleetwood%20Mac
def test_csv_keeps_turkish_characters_and_neutralises_formulas(): ...   # a title starting with "=" is prefixed with "'"
```

- [ ] **Step 3: Run both.** Expected: FAIL.
- [ ] **Step 4: Implement.**
  - Paths: `/me`, `/me/tracks` (song in `track`, limit 50), `/me/playlists` (limit 50), `/playlists/{id}/items` (song in `item`, limit 100), `/me/albums`, `/me/shows`, `/me/following?type=artist`.
  - Entries match across reads on list, track and `occurrence`.
  - Endpoints: `POST /api/library/read` starts a read. `GET /api/library` returns lists with counts and `movable`, and `reading: str | null` with the latest progress message while a read runs. `GET /api/library/export?format=json|csv` downloads the copy.
- [ ] **Step 5: Run again.** Expected: PASS.
- [ ] **Step 6: Commit.** `git commit -m "feat: read and export the Spotify library"`

---

### Task 8: The YouTube adapter

**Files:**
- Modify: `backend/segue/targets/base.py`
- Create: `backend/segue/targets/youtube.py`
- Test: `backend/tests/targets/test_youtube.py`

**Interfaces:**
- Consumes: `Allowance`, `SignIns.token`, `Video`, `FakeYouTube`.
- Produces:

```python
@dataclass(frozen=True)
class TargetPlaylist: id: str; title: str; description: str; count: int
class Target(Protocol):
    limits: Limits
    async def search(self, query: str) -> list[Video]
    async def videos(self, ids: Sequence[str]) -> list[Video]
    async def liked_among(self, ids: Sequence[str]) -> set[str]      # which of these the user already likes
    async def playlists(self) -> list[TargetPlaylist]
    async def playlist_video_ids(self, playlist_id: str) -> list[str]
    async def count_in_playlist(self, playlist_id: str, video_id: str) -> int
    async def like(self, video_id: str) -> None
    async def create_playlist(self, title: str, description: str) -> str      # private
    async def add_to_playlist(self, playlist_id: str, video_id: str, position: int | None) -> None
YOUTUBE_LIMITS = Limits(100, 10_000, 200, 50, 1, "America/Los_Angeles", 5_000)
class YouTube(Target):  def __init__(self, settings, signins, allowance, http, country: str | None = None)
def video_id_from_link(text: str) -> str | None
def playlist_title(name: str) -> str
```

- [ ] **Step 1: Write the failing tests**

```python
async def test_search_request(): ...      # type=video, videoCategoryId=10, maxResults=50, regionCode=country (left out when unset); HTML entities decoded
async def test_search_costs_one_search_and_one_read(): ...       # durations and credits come from one videos.list call
async def test_topic_videos_carry_credits(): ...                 # from the description; empty for ordinary uploads
async def test_blocked_videos_are_dropped(): ...                 # regionRestriction blocked or not allowed; private
async def test_charges_before_sending(): ...                     # the row is committed even when the request fails
async def test_playlists_and_their_videos_read_every_page(): ...
async def test_liked_among_asks_50_at_a_time(): ...               # 120 ids -> 3 reads
async def test_position_is_sent_only_when_given(): ...
@pytest.mark.parametrize("status,reason,kind", [
    (429, None, "busy"), (500, None, "busy"), (503, None, "busy"), (403, "rateLimitExceeded", "busy"),
    (403, "quotaExceeded", "allowance"), (401, "authError", "signed_out"), (401, "youtubeSignupRequired", "no_channel"),
    (404, "videoNotFound", "video_removed"), (403, "videoRatingDisabled", "rating_disabled"),
    (403, "playlistContainsMaximumNumberOfVideos", "playlist_full"), (404, "playlistNotFound", "playlist_gone"),
    (403, "accessNotConfigured", "signed_out"), (409, "videoAlreadyInPlaylist", "already_there"),
    (400, "somethingNew", "unknown"),
])
async def test_errors(status, reason, kind): ...
async def test_timeout_is_busy(): ...
async def test_quota_error_marks_the_right_bucket_spent(): ...   # search -> "searches", anything else -> "units"
@pytest.mark.parametrize("text", ["https://music.youtube.com/watch?v=dQw4w9WgXcQ&list=x", "https://youtu.be/dQw4w9WgXcQ?t=3", "https://www.youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"])
def test_video_link(text): ...            # and None for "https://example.com/watch?v=dQw4w9WgXcQ"
def test_playlist_title():
    assert playlist_title("a<b>c") == "abc"
    assert len(playlist_title("x" * 300)) == 150
    assert playlist_title("  <> ") == "Untitled playlist"
```

- [ ] **Step 2: Run.** `uv run pytest tests/targets -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Every request goes through one private method that charges, sends and maps errors. `liked_among` uses `videos/getRating` with up to 50 IDs a call. Do not read likes with `videos.list?myRating=like`: on a real account it stopped at 968 of 2,636. Titles and channel names come from `videos.list`, which returns plain text; the ones in `search.list` contain HTML entities. `count_in_playlist` uses `playlistItems.list` with `playlistId` and `videoId`. If the trial found different costs, change `YOUTUBE_LIMITS` here.
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: add the YouTube adapter"`

---

### Task 9: Plan and estimate

**Files:**
- Create: `backend/segue/planner/{__init__,order,estimate,writes}.py`
- Test: `backend/tests/planner/test_planner.py`

**Interfaces:**
- Consumes: models, `Limits`.
- Produces:

```python
def song_order(session) -> list[int]                    # track ids; reads selected lists and Migration.first_lists
@dataclass(frozen=True)
class SongCost: track_id: int; needs_search: bool; writes: int
@dataclass(frozen=True)
class Estimate: days: int; boards: tuple[tuple[int, ...], ...]; limited_by: Literal["searches", "writes"]
def estimate(songs: Sequence[SongCost], limits: Limits, searches_left: int, writes_left: int) -> Estimate
def song_costs(session) -> list[SongCost]               # unfinished songs, in order
def sync_writes(session) -> int                         # creates missing Write rows, returns how many
```

- [ ] **Step 1: Write the failing tests**

`lib(songs, entries, lists)` gives each song one write, spreads `entries` over songs in turn, and adds one write to each of the first `lists` songs.

```python
@pytest.mark.parametrize("library,days", [((300, 200, 5), 4), ((1000, 0, 0), 11), ((1000, 600, 10), 11), ((1000, 1500, 15), 13)])
def test_estimate_matches_spec(library, days): assert estimate(lib(*library), YT, 100, 196).days == days
def test_boards():             # 1,000 likes -> 96, 95, 95, 95, 96, 95, 95, 95, 96, 95, 47, limited_by "searches"; 1,500 entries -> limited_by "writes"
def test_partly_used_day():    # 250 likes with 40 searches left -> board sizes 39, 95, 95, 21
def test_empty_library():      # days == 0
def test_order_is_likes_oldest_first_then_playlist_only_songs(): ...
def test_chosen_playlists_go_first(): ...
def test_unselected_and_unmovable_lists_are_ignored(): ...
def test_sync_writes_is_repeatable():      # keys "playlist:{list}", "like:{track}", "entry:{entry}"; second call returns 0
def test_append_list_has_no_playlist_write(): ...
```

- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** `estimate` repeats this for each day until every song is finished:
  1. Take songs in order. A song without a match needs one search, and every 20th such song (`SECOND_SEARCH_EVERY = 20`; Task 12b corrects this to 10) needs two. If searches run out before the song has all it needs, the day ends, and the rest is spent on the next day.
  2. Use up writes for that song. If some remain when writes run out, the day's writing ends. A song joins the board of the day its last write is made.
  3. Spend leftover searches on the next songs without a match.
  4. Reset both allowances.

  `limited_by` is whichever limit ended more days. A playlist's creation counts towards its first song.
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: plan the move and estimate its length"`

---

### Task 10: The worker

**Files:**
- Create: `backend/segue/worker/{__init__,runner,events,status}.py`
- Test: `backend/tests/worker/test_runner.py`, `test_status.py`

**Interfaces:**
- Consumes: `Target`, `Allowance`, `decide`, `accept_from_other_search`, `song_order`, `sync_writes`.
- Produces:

```python
SongStatus = Literal["moved", "waiting", "review", "failed", "skipped"]
def song_status(session, track_id: int) -> SongStatus
def failure_text(kind: ErrorKind, playlist: str | None) -> str
class Events:  def publish(self, event: dict) -> None; def subscribe(self) -> AsyncIterator[dict]
StopReason = Literal["done", "allowance", "signed_out", "repeated_failures", "paused"]
class Runner:
    def __init__(self, sessions, target: Target, allowance: Allowance, clock, sleep, events)
    # Task 12 adds a keyword parameter: source: Source | None = None
    async def run_once(self, stop_after_moved: int | None = None, max_songs: int | None = None) -> StopReason
    async def run_forever(self) -> None
    def wake(self) -> None
```

- [ ] **Step 1: Write the failing tests** against `FakeYouTube` with a fake clock and a recorded `sleep`

```python
async def test_moves_a_small_library(): ...             # 3 likes, 1 playlist of 2: likes in Spotify order, playlist exact, private
async def test_song_already_liked_uses_no_write(): ...
async def test_append_adds_only_missing_songs_at_the_end(): ...
async def test_late_song_goes_to_its_place_in_new_playlist(): ...   # approve song 2 of 3 last -> order 1, 2, 3
async def test_second_search_only_when_first_finds_nothing(): ...    # first query has the quoted phrase, second is plain
async def test_allowance_ends_between_the_two_searches(): ...       # next day sends only the second; review shows the best 5 of both
async def test_one_search_can_settle_several_songs(): ...
async def test_searches_ahead_when_writes_run_out(): ...            # 100 searches used on day one, writes stop at 196
async def test_review_does_not_block(): ...                         # song 1 in review, songs 2 and 3 moved
async def test_retries_then_fails_and_carries_on(): ...             # sleeps [2, 4, 8, 16, 32]; song 1 failed, song 2 moved
async def test_failed_playlist_entry_keeps_the_like(): ...          # retry sends only the entry
async def test_playlist_full_fails_the_rest_of_that_list(): ...
async def test_ten_equal_failures_in_a_row_pause(): ...             # 9 failures and a success do not
async def test_searches_are_a_second_apart(): ...                   # also while searching ahead
async def test_early_quota_error_waits(): ...                       # "allowance"; nothing marked failed
async def test_signed_out_pauses_with_write_still_waiting(): ...
async def test_two_songs_with_the_same_video(): ...                 # one like sent; second already_there; both "moved"
async def test_refused_repeat_counts_as_already_there(): ...        # error_kind "already_there"; one found beforehand has none
async def test_wakes_after_sleeping_through_reset(): ...            # clock jumps 3 days during a 60 s sleep -> next pass runs
async def test_run_forever_stops_when_paused_and_resumes_on_wake(): ...
def test_failure_text():
    assert failure_text("busy", None) == "YouTube did not respond."
    assert failure_text("video_removed", None) == "The video was removed."
    assert failure_text("playlist_full", "Road trip") == "The YouTube playlist “Road trip” is full."
    assert failure_text("playlist_gone", "Road trip") == "The YouTube playlist “Road trip” no longer exists."
```

- [ ] **Step 2: Run.** `uv run pytest tests/worker -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - Matching: search with `artist_search_query`, save the best 5 as candidates and set `searches_done` to 1. If nothing is accepted, search with `search_query` and set it to 2. Nothing from the first search can be accepted later, so the second decision looks at the new videos only, and review shows the best 5 of both. Wait at least 1 second between searches, because YouTube refused some in quick succession.
  - For each song in order: match, then create any missing playlist, like, and add entries. Commit `sending` before each call and the result after it.
  - The position in a new playlist is the number of finished entries before it. In an existing playlist, send none.
  - Before sending a like, ask `liked_among` for that video. If it is already liked, the write is `already_there`. Load the contents of existing playlists once per run and keep them up to date in memory.
  - After each search, offer the results to other songs without a match through `accept_from_other_search`.
  - Set `Track.handled_on` to the Pacific date when a song first becomes moved, in review or failed. Never change it later.
  - `run_forever` sleeps 60 seconds at a time and compares the clock with the reset. It never sleeps until a calculated time.
  - Events: `{"type": "song", "id", "status"}`, `{"type": "state", "state", "reason"}`, `{"type": "allowance"}`.
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: move songs day by day"`

---

### Task 11: Crash recovery

**Files:**
- Create: `backend/segue/worker/recovery.py`
- Modify: `backend/segue/worker/runner.py` (call `recover` at the start of `run_once`), `backend/tests/fakes/youtube.py`
- Test: `backend/tests/worker/test_recovery.py`

**Interfaces:**
- Consumes: `Target.count_in_playlist`, `Target.playlists`, `SourceList.ref_code`.
- Produces: `async def recover(sessions, target: Target) -> None`; `FakeYouTube.crash_on(write_number: int, when: Literal["before", "after"])`, which raises `SimulatedCrash(BaseException)` once.

- [ ] **Step 1: Write the failing test**

```python
# Songs 1-4 are liked; new playlist [1, 2, 1, 5]; existing playlist gains songs 3 and 4.
# 4 likes + 1 playlist + 4 entries + 2 entries = 11 writes
@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("n", range(1, 12))
async def test_crash_at_any_write(n, when):
    fake.crash_on(n, when)
    with pytest.raises(SimulatedCrash): await runner().run_once()
    assert await runner().run_once() == "done"          # new Runner, same database file
    assert fake.likes == EXPECTED_LIKES
    assert fake.playlists == EXPECTED_PLAYLISTS         # same titles, same order, no extras
async def test_recovery_without_allowance_waits(): ...  # rows stay "sending"; run_once returns "allowance"
```

- [ ] **Step 2: Run.** Expected: FAIL for "after" on playlist and entry writes.
- [ ] **Step 3: Implement `recover`** for rows in `sending`:
  - Like: back to `waiting`.
  - Entry: `done` if YouTube has more copies of the video in that playlist than there are finished entries for it. Otherwise `waiting`.
  - Playlist: `done` if a playlist's description contains `ref_code`. Otherwise `waiting`. The description ends with "Moved with Segue (ref {ref_code})".
- [ ] **Step 4: Run again.** Expected: 23 PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: recover from a crash at any point"`

---

### Task 12: Final check, data age and clean-up

**Files:**
- Create: `backend/segue/worker/finish.py`
- Modify: `backend/segue/worker/runner.py`
- Test: `backend/tests/worker/test_finish.py`

**Interfaces:**
- Produces:

```python
@dataclass(frozen=True)
class Report: songs_moved: int; songs_total: int; new_from_spotify: int; spotify_checked: bool; missing: int; repeats_refused: int
async def final_check(sessions, source: Source, target: Target) -> Report | None   # None: new songs were added, keep running
async def refresh_old_matches(sessions, target: Target, clock) -> None
async def clean_up(sessions, signins: SignIns) -> None
```

- [ ] **Step 1: Write the failing tests**

```python
async def test_new_spotify_songs_are_added_to_the_plan(): ...      # state returns to "running"
async def test_check_works_without_spotify(): ...                  # spotify_checked False, no exception
async def test_song_missing_on_youtube_becomes_a_failure(): ...    # kind "not_found_at_check", listed and retryable
async def test_shared_video_is_not_reported_missing(): ...
async def test_review_and_failed_songs_do_not_block_finishing(): ...
async def test_approving_after_finish_moves_the_song(): ...        # "finished" -> "running" -> "finished"
async def test_matches_older_than_29_days_are_refreshed(): ...     # removed video -> back to waiting for a new match
async def test_clean_up(): ...   # Google access revoked; tokens, matches, candidates and allowance rows gone; library export still works
async def test_clean_up_when_google_is_unreachable(): ...          # local data still deleted; result says access was not revoked
```

- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** The runner calls `refresh_old_matches` at the start of each allowance day, and `final_check` when no song is waiting.
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: check the result and clean up"`

---

### Task 12b: YouTube's daily search limit (added after the live check of 2026-12-24)

YouTube reports the end of the day's searches as HTTP 429 `rateLimitExceeded`; only the error details (`quota_unit` `1/d/…`) name the daily limit. The first refusals come before the limit, and some searches still get through between them.

- The adapter raises `busy` with `daily_limit=True` for such a search.
- The worker waits 60, 120, 240 and 480 seconds. If the last try is refused as well, the day's searches count as spent and the pass ends with "allowance". No song fails because of it.
- The estimate plans with 8 refused searches a day and a second search for 1 song in 10: 4, 12, 12 and 13 days for the four libraries in the design. This replaces the numbers in Task 9.

---

### Task 13: The app's API

**Files:**
- Create: `backend/segue/api/{migration,attention}.py`
- Modify: `backend/segue/main.py` (start and stop the runner with the app), `backend/segue/api/library.py`
- Test: `backend/tests/api/test_flow.py`, `test_attention.py`

**Interfaces:**
- Consumes: everything above.
- Produces these endpoints. Response shapes are Pydantic models, exported as `openapi.json` for Task 14.

| Endpoint | Body and response |
|---|---|
| `GET /api/library` | Adds `same_name: bool` to each playlist, from `Target.playlists()` read once after sign-in |
| `GET /api/limits` | `{searches_per_day, writes_per_day, searches_left, writes_left, next_reset, list_size}` |
| `POST /api/plan` | `{lists: [{id, mode}], first: [id], country}` → `{days, finishes_at, limited_by, songs, likes, new_playlists, existing_playlists}`. Saves the choice. |
| `GET /api/migration` | `{state, pause_reason, account_name, report}` |
| `GET /api/migration/shelf` | `{moved, total, finishes_at, limited_by, boards: [{starts_at, kind: past\|today\|planned, songs: [{id, title, artist, status, reason}]}]}` |
| `POST /api/migration/test` | Starts the 5-song test |
| `POST /api/migration/test/answer` | `{appeared: bool}` |
| `POST /api/migration/start`, `/pause`, `/resume` | New state |
| `GET /api/migration/events` | Server-sent events from `Events` |
| `GET /api/review` | Songs with up to 5 candidates |
| `POST /api/review/{track_id}` | `{video_id}`, `{link}` or `{skip: true}` |
| `GET /api/failures`, `POST /api/failures/retry` | `{track_ids: [id]}`; an empty list retries all |
| `GET /api/by-hand`, `POST /api/by-hand/{item_id}` | `{done: bool}` |
| `POST /api/finish` | `{google_access_revoked: bool}` |

- [ ] **Step 1: Write the failing tests**

```python
async def test_full_move_over_three_days(): ...           # 250 likes: sign in, read, plan, test, start, two resets, finished
async def test_start_needs_a_yes_after_the_test(): ...    # 409 before; appeared=false returns to "choosing", and the test can run again
async def test_test_moves_five_songs_even_if_some_need_review(): ...   # tries at most 15
async def test_test_with_playlists_only_creates_first_playlist(): ...
async def test_double_start_runs_one_worker(): ...
async def test_plan_cannot_change_while_running(): ...    # 409
async def test_shelf_keeps_past_boards(): ...             # song approved on day 3 stays on its day 1 board as moved
async def test_restart_continues_a_running_move(): ...    # new app on the same data directory
async def test_review_with_link(): ...                    # accepted; an unusable link gives 422 "That isn't a YouTube link."
async def test_choosing_another_match_replaces_failed_video(): ...
async def test_retry_sends_only_failed_parts(): ...
async def test_two_playlists_with_one_name(): ...         # only the first may use "append"; the second gives 422
async def test_responses_contain_no_credentials(): ...    # scan every response of the full move
```

- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Planned boards come from `estimate`, and past boards from `Track.handled_on`. The runner starts with the app and does nothing unless the state is `testing`, `running` or `checking`.
- [ ] **Step 4: Run all backend tests.** `uv run pytest && uv run ruff check . && uv run mypy segue`. Expected: PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: add the app API"`

---

# Part 3: Interface and release

Before Task 14, load the `frontend-design` skill and reread section 9 of the spec.

### Task 14: Interface foundation and Set up

**Files:**
- Create: `frontend/` (Vite React TypeScript), `src/styles/{tokens,base}.css`, `src/api/{client,types,events}.ts`, `src/copy/limits.ts`, `src/ui/{Page,Footer,Button,Notice}.tsx`, `src/screens/{Setup,Privacy}.tsx`, `src/App.tsx`
- Test: `src/copy/limits.test.ts`, `src/screens/Setup.test.tsx`

**Interfaces:**
- Consumes: `openapi.json`, turned into `src/api/types.ts` with `openapi-typescript`.
- Produces: `copy.*` functions for every row of section 10 (`copy.length(days, searches, songsPerDay)`, `copy.waiting(next, count)`, `copy.whyLimit(limitedBy, limits)` and so on); `<Page title>`; `useEvents()`, which updates TanStack Query data.
- Routes: `/setup`, `/choose`, `/test`, `/start`, `/`, `/needs-you`, `/by-hand`, `/finished`, `/settings`, `/privacy`. `App` sends people to the screen that fits `Migration.state`.

- [ ] **Step 1: Write the failing tests**

```ts
test("length", () => expect(copy.length(12, 100, 84)).toBe("This will take about 12 days. YouTube lets each person search 100 times a day, and some songs need two searches, so about 84 songs move each day."))
test("one day", () => expect(copy.length(1, 100, 84)).toBe("This will take one day."))
test("waiting", () => expect(copy.waiting(new Date("2026-12-24T08:00Z"), 100, "Europe/Istanbul")).toBe("Today's songs are done. The next 100 start at 11:00."))
// one test per remaining row of section 10, with its exact text
test("Setup shows both redirect addresses with a copy button")
test("Setup explains a missing YouTube channel")   // "This Google account has no YouTube channel. Open YouTube, create one, then connect again."
test("Setup says to keep Spotify Premium and which Google account to use")
```

- [ ] **Step 2: Run.** `npm test`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - `tokens.css` holds the light and dark colours from section 9, switched by `prefers-color-scheme`.
  - Fonts: `@fontsource-variable/sofia-sans` and `@fontsource-variable/sofia-sans-condensed`, bundled. Song titles fall back to system fonts for Japanese, Korean, Chinese and Arabic.
  - One left-aligned column, text up to `70ch`, visible focus outlines.
  - `Footer` links to `/privacy` and `https://www.youtube.com/t/terms`.
  - `Privacy` says what is stored, that it stays on this computer, how to delete it, and links Google's privacy policy and `https://security.google.com/settings/security/permissions`.
  - Set up asks for the client IDs and the Google secret.
- [ ] **Step 4: Run again.** `npm test && npm run build`. Expected: PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: add interface foundation and set-up"`

---

### Task 15: Choose, test and start

**Files:**
- Create: `frontend/src/screens/{Choose,Test,Start}.tsx`
- Test: matching `*.test.tsx` files

**Interfaces:**
- Consumes: `GET /api/library`, `POST /api/plan`, `GET /api/limits`, `POST /api/migration/test`, `/test/answer`, `/start`; `copy.*`.

- [ ] **Step 1: Write the failing tests**

```ts
test("estimate updates when a playlist is unticked")
test("playlists by others are listed, disabled and explained")        // "Made by Spotify, so it can't be moved."
test("same-named playlist offers: Add missing songs to it / Make a new playlist")
test("a list above 5,000 songs shows the size warning")
test("albums and podcasts are explained, with their counts")
test("country is preselected from the browser language and can be changed")
test("download buttons for JSON and CSV appear once the library is read")
test("test button reads: Like 5 songs on YouTube")
test("answering no shows what to check and offers: Test again")
test("start button names the action and the account")   // "Like 995 songs, create 10 playlists and add songs to 2 existing ones on Jane Doe"
test("start screen shows length, daily writes, open once a day, shared likes, changes during the move, no bulk undo")
test("parts with zero are left out of the button")      // likes only: "Like 995 songs on Jane Doe"
```

- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Choose is a plain list with checkboxes and an estimate line that stays in view. "Which songs go first?" lists the chosen playlists. After a "no", show the YouTube Music setting recorded in `docs/trial-results.md`, then the account name to compare.
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: choose, test and start a move"`

---

### Task 16: The shelf

**Files:**
- Create: `frontend/src/shelf/{Shelf,Board,Spine,BoardList}.tsx`, `src/shelf/shelf.css`, `src/screens/Home.tsx`
- Test: `src/shelf/Shelf.test.tsx`

**Interfaces:**
- Consumes: `GET /api/migration/shelf`, `useEvents()`, `copy.waiting`, `copy.whyLimit`.

- [ ] **Step 1: Write the failing tests**

```ts
test("one board per day with its local date, and today marked Today")
test("board summary counts each status in words")     // "95 moved", "3 to review", "2 failed"
test("spine label gives title, artist and status")    // "Creep, Radiohead, moved"
test("each board is one tab stop and arrow keys move between spines")
test("a song event changes only that spine")
test("Show as a list gives a table with the same songs")
test("when writes are the limit, the text names writes")
test("paused after sign-out says: Sign in to Google again to continue.")
test("shows the finish date, the keep-Premium note and the open-once-a-day note")
```

- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**

| Status | Drawing |
|---|---|
| waiting | 1 px outline in Waiting |
| moved | Petrol fill |
| review | Raised 10 px, Marigold fill, 1 px Ink outline |
| failed | Raised 10 px, Plum fill, notch cut from the top edge |
| skipped | 60% height, Waiting outline |

  - Spines share the board's width, 2 to 12 px each. Pointing at or focusing one widens it and shows the title in Sofia Sans Condensed, set vertically.
  - A newly moved spine slides down over 240 ms. With reduced motion, changes are instant.
  - Below 640 px, the whole board is one button that opens it as a list, because spines are too narrow to tap.
  - Use `content-visibility: auto` on boards, so 5,000 songs stay smooth.

- [ ] **Step 4: Run again, then look at it.** Expected: PASS. Take screenshots at 1280 and 375 px, light and dark, with a 1,000-song example. Compare them with section 9 and fix what looks generic or unclear.
- [ ] **Step 5: Commit.** `git commit -m "feat: show the move as a record shelf"`

---

### Task 17: Needs you, by hand, finished and settings

**Files:**
- Create: `frontend/src/screens/{NeedsYou,ByHand,Finished,Settings}.tsx`
- Test: matching `*.test.tsx` files

**Interfaces:**
- Consumes: `/api/review`, `/api/failures`, `/api/by-hand`, `/api/finish`, `/api/limits`, `/api/connections`.

- [ ] **Step 1: Write the failing tests**

```ts
test("review shows song length next to each candidate's length and a link to listen")
test("Use this match is disabled until something is chosen")
test("pasted text that isn't a YouTube link shows: That isn't a YouTube link.")
test("after approval the next song gets focus")
test("late approval shows the order note")
test("failed songs show the reason, and Choose another match only when the video is the problem")
test("Retry all sends an empty list")
test("nothing left shows: Nothing needs you right now.")
test("by-hand items are grouped by kind, open YouTube Music and can be ticked off")
test("Finished shows songs moved, songs left with reasons, and whether Spotify was checked again")
test("Finished says Spotify can be cancelled only when nothing is waiting, in review or failed")
test("Remove access and data asks first and says what is deleted")
test("Settings shows today's usage and the second-project warning")
```

- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Follow the "Needs you" sketch in section 9. Show the Spotify logo, at least 70 px wide, wherever Spotify titles are listed, and the YouTube logo, at least 20 px high, next to YouTube results. Use the official files unchanged.
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Commit.** `git commit -m "feat: review, retry and finish a move"`

---

### Task 18: Browser tests

**Files:**
- Create: `backend/tests/e2e_app.py`, `frontend/playwright.config.ts`, `frontend/e2e/{move,problems,access}.spec.ts`

**Interfaces:**
- Consumes: `create_app`, both fakes.
- Produces: `uv run python -m tests.e2e_app`, which serves the app and both fakes on port 8321 with a test clock and `POST /__test__/next-day`, `/__test__/fail-next` and `/__test__/reset`. These routes exist only in this file.

- [ ] **Step 1: Write the tests**

| File | Covers |
|---|---|
| `move.spec.ts` | 250 likes and 2 playlists from Set up to Finished over 3 days; a page reload halfway; the JSON download |
| `problems.spec.ts` | Expired Google sign-in, a removed video replaced by a pasted link, a used-up allowance, a missed day |
| `access.spec.ts` | Every screen: no axe violations in light and dark, usable by keyboard alone, no sideways scrolling at 360 px, no animation with reduced motion, no request outside `127.0.0.1` |

- [ ] **Step 2: Run.** `npx playwright test`. Expected: PASS. Fix the app, not the test, when one fails.
- [ ] **Step 3: Commit.** `git commit -m "test: cover the whole move in a browser"`

---

### Task 19: Packaging and open source

**Files:**
- Create: `Dockerfile`, `.dockerignore`, `docker-compose.yml`, `.env.example`, `README.md`, `CONTRIBUTING.md`, `LICENSE`, `.github/workflows/ci.yml`, `docs/images/`
- Modify: `docs/trial-results.md`

**Interfaces:**
- Consumes: the finished app.

- [ ] **Step 1: Package it.** A Node stage builds the frontend. A `python:3.13-slim` stage runs the app as a non-root user. Compose publishes `127.0.0.1:8321:8321`, keeps data in a named volume, and uses `restart: unless-stopped`. `.env.example` lists only the optional `APP_SECRET_KEY`.

- [ ] **Step 2: Check the package** (start Docker Desktop first)

```bash
docker compose up --build -d
curl -s http://127.0.0.1:8321/api/health        # {"ok":true}
docker compose port segue 8321                  # 127.0.0.1:8321
docker compose restart && curl -s http://127.0.0.1:8321/api/migration   # state unchanged
```

- [ ] **Step 3: Write the documents**
  - `README.md`: what it does, a shelf screenshot with made-up songs, the limits up front, how to create both apps step by step with screenshots, how to start, how to delete everything, and "Not affiliated with Spotify or YouTube".
  - `CONTRIBUTING.md`: running the tests, and adding a `Source` or `Target`.
  - `LICENSE`: MIT. Ask the owner which name to use.

- [ ] **Step 4: Add CI** for pull requests: backend tests, ruff, mypy, frontend tests, build, Playwright, and a Docker build.

- [ ] **Step 5: Search the history for secrets and personal data**

Run: `git log -p | grep -nE "GOCSPX-|ya29\.|refresh_token\"?: ?\"[^\"]{20}"`
Expected: no output. Also check that `trial/out` never appears in `git log --name-only`.

- [ ] **Step 6: Confirm the 8-day sign-in check** from Task 1 and record it. If it failed, add "Sign in again every 7 days" to Set up and the README.

- [ ] **Step 7: Commit.** `git commit -m "chore: package and document release 1"`

- [ ] **Step 8: The owner's own move.** Run the packaged app with the real accounts: the 5-song test first, then the full move. Publish the repository only when the owner asks.
