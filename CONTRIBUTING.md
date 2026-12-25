# Contributing

## Report a fault

Open an issue on GitHub and say:

- what you did, what you expected and what happened instead
- the sentence that Segue shows, word for word
- your computer's system, your browser and the output of `docker compose version`
- the last lines of `docker compose logs --tail 50`

**Never post keys or personal data.** That means: client secrets, sign-ins, the files in Segue's
data folder (`segue.db`, `secret.key`) or in `data/`, your `.env`, and the list of songs that you
can download from Segue. The log is made to hold no keys and no song titles, but read what you post.
In pictures of the screen, the names of your accounts and playlists can be seen.

If the fault lets somebody reach another person's data or accounts, don't describe it in an issue.
Use "Report a vulnerability" under "Security" on GitHub, if this repository offers it. Otherwise open
an issue that only asks for a private way to report it.

## Set up

You need [uv](https://docs.astral.sh/uv/), which also gets the right Python, and Node.js (the version
is in `frontend/.nvmrc`). Docker is not needed.

```
cd frontend && npm ci && npm run build
cd ../backend && uv run python -m segue
```

Segue is then at <http://127.0.0.1:8321>, with its data in `backend/data`. Two copies can't run at
once, and that includes the one in Docker.

| Setting | What it does |
|---|---|
| `SEGUE_DATA_DIR` | Another data folder |
| `SEGUE_PORT` | Another port. The addresses at Spotify and Google have to change with it. |
| `SEGUE_INTERFACE_DIR` | Another folder with the built interface |
| `SEGUE_HOST` | Where Segue listens. Leave it alone outside of a container: with anything but `127.0.0.1`, others in your network could use your accounts. |
| `APP_SECRET_KEY` | See `.env.example` |

To work on the interface, leave the backend running and start this next to it. Changes then show up
at <http://127.0.0.1:5173> at once. Only a sign-in leads back to port 8321, which shows what
`npm run build` has made.

```
cd frontend && npm run dev
```

## Scenes

You need no account to see the app in the middle of a move. A scene is the real app with a made-up
library, over stand-ins for Spotify, Google and YouTube:

```
cd backend && uv run python tests/scenes.py running
```

It serves <http://127.0.0.1:8321> until Ctrl+C. `--help` lists all scenes and libraries. A scene goes
through days of a move first, so some take a minute to start.

## Tests

```
cd backend
uv run pytest -q
uv run ruff check . && uv run ruff format --check . && uv run mypy

cd ../frontend
npm test
npm run lint
npm run build
npm run types:check
npx playwright install chromium   # once
npm run test:e2e
```

`npm run test:e2e` goes through a whole move in a browser. It needs port 8321, so stop Segue first.
If you change what the API answers, run `npm run types` and commit the result. If you change the
shelf, run `npm run pictures` for the pictures of the README.

The same checks run for every pull request, together with a build of the container.

## Rules

- **No test contacts a real service.** Everything outside is a stand-in from `backend/tests/fakes`,
  and a request to any other host fails the test.
- **No personal data and no keys** in code, tests, logs, messages or pictures. Use invented or
  well-known titles.
- **Time comes from the clock that is passed in** (`segue/clock.py`), and waiting from the `sleep`
  that is passed in. A test goes through days of a move in seconds.
- Database sessions are short and never held across an `await`.
- **Every change of the database needs a new migration** in `backend/migrations/versions`. The first
  one never changes again, because real moves have begun with it. A test compares the migrations with
  `segue/models.py`.
- `segue/matching` and `segue/planner` know nothing about the network.
- Only official interfaces. No scraping, and no second Google project.
- The interface takes every limit from the API and writes none of its own.
- A message to the user says what happened and what to do, in plain words.

The reasons behind all this are in the
[design](docs/superpowers/specs/2026-12-22-spotify-to-youtube-music-design.md).

## Add a source or a target

A source reads a library. A target is the service that songs move to. The worker only knows these two
protocols:

| Protocol | In | Methods |
|---|---|---|
| `Source` | `backend/segue/sources/base.py` | `read(progress)`, which returns a `Library` |
| `Target` | `backend/segue/targets/base.py` | `search`, `videos`, `liked_among`, `playlists`, `playlist_video_ids`, `count_in_playlist`, `like`, `create_playlist`, `add_to_playlist`, and `limits` |

`Spotify` in `sources/spotify.py` and `YouTube` in `targets/youtube.py` are the examples to follow.

What both have to do:

- Raise `ServiceError` with one of the kinds in `segue/errors.py`. The worker decides by the kind
  whether to wait, go on or pause.
- Ask `SignIns` in `segue/signin.py` for access, and never log or show a token.
- Never leave anything out in silence. A source puts what can't be moved on the by-hand list
  (`ByHand`) and sets `complete` to false if it could not read everything.

What a target has to do besides:

- State its `Limits`, and take each request from the `Allowance` before sending it.
- Bear a crash: `liked_among`, `playlists` and `count_in_playlist` are how the worker finds out
  whether something was sent already.

Release 1 has one of each, so some places still name them. For a new one, these have to change too:

- `segue/main.py`, which puts the parts together
- `segue/signin.py` (`Service`, the scopes, the way to sign in) and the addresses in
  `segue/config.py`
- `segue/move/existing.py` and `segue/move/decisions.py`, which take the rules for playlist titles
  and for links from `segue/targets/youtube.py`
- names in the data: `spotify_id` and `movable` in `segue/sources/base.py`, `Video` in
  `segue/matching/score.py`
- in the interface: `frontend/src/screens/setup`, and the sentences that name a service

And the tests: a stand-in next to `tests/fakes/spotify.py` and `tests/fakes/youtube.py`, based on
`FakeService` (or on `FakeOAuth`, if one signs in there), that answers like the real service,
including its errors and its limits. Give its host to `Internet` in `tests/conftest.py`. Then test
your class against it, as `tests/sources/test_spotify.py` and `tests/targets/test_youtube.py` do.

Please open an issue before you begin, so that we can agree on the way.
