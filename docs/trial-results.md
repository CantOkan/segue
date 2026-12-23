# Write trial results

No song titles, no account names, no tokens in this file. Answers and counts only.

## Apps: page and button names seen

The README needs these. Write what you actually clicked, in order.

### Spotify developer dashboard

| Step | Page name | Button or field name |
|---|---|---|
| | | |

### Google Cloud

| Step | Page name | Button or field name |
|---|---|---|
| | | |

## Sign-in (Step 3)

| Question | Answer |
|---|---|
| Did Google accept the redirect `.../api/connect/youtube/callback`? If not, did `--root-redirect` work? | Yes, with the path. `--root-redirect` was not needed |
| Did Personal mode accept the scope, or was Testing mode needed? | Yes. The owner believes the project is in Personal mode; not checked in the console |
| Does the Google account have a YouTube channel? | Yes |
| Did both sign-ins print the account name? | Spotify yes. Google signed in, but the first call failed until YouTube Data API v3 was enabled in the project |

## Write trial (Step 4)

| Question | Answer |
|---|---|
| Did `--dry-run` choose one " - Topic" video, one other video and a third? | Yes |
| Playlist order printed by the script | A, C, B, with the repeated A last |
| Response to the repeated A (accepted or rejected, and the reason) | Accepted, added as a second entry |
| Script's final allowance count (units, searches) | 367 units of that day, of which 350 for 7 writes |

## YouTube Music (Step 5)

| Question | Needed | Answer |
|---|---|---|
| Are both songs in Liked Music, with the second one on top? | Yes | |
| Does this depend on a YouTube Music setting for likes from YouTube? | Record the answer | |
| Is "Segue trial" there, in the order A, C, B? | Yes | |
| Was the repeated A accepted? | Record the answer | |
| Does usage in Google Cloud match the script's count? | Yes, or record the real costs | |

## Cleanup (Step 6)

| Question | Answer |
|---|---|
| Did `--undo` remove both likes and the playlist? | |
| Real cost per call, if different from 50 / 50 / 50 / 50 / 1 / 100 searches | |

## Token check after 8 days

Refresh the Google token again with `uv run signin.py google --refresh`.

| Item | Answer |
|---|---|
| Date signed in | 2026-12-23 |
| Date to run the check (sign-in date + 8 days) | 2026-12-31 |
| Did the refresh work? | |

## Search trial

Run `cd trial && uv run search.py`, open `trial/out/review.csv`, mark wrong ones with `x`, then run `uv run search.py --result`. Counts only: no titles.

| Question | Answer |
|---|---|
| Searches used (total over all runs) | 98 saved, 2 refused for now |
| Accepted (needs at least 80 of 100) | 95 of 98 after the rule adjustment (96 before) |
| Wrong among accepted (needs at most 1) | |
| Not accepted: score below 0.80 | 0 |
| Not accepted: version words differ | 2 |
| Not accepted: no results | 1 |
| Accepted from a Topic channel / the artist's own channel / another channel | 47 / 23 / 25 |
| Did the test pass? | |
| If rules were adjusted: how many songs were added to `CASES`, and the counts after rerunning with `--offline` | |

## Search trial, second sample (likes 101 to 200, artist-first)

Run `cd trial && uv run search.py --older`, open `trial/out/older/review.csv`, mark wrong ones with `x`, then run `uv run search.py --older --result`. The test passes with at least 80% of the scored songs accepted and at most 1 wrong. Counts only: no titles.

| Question | Answer |
|---|---|
| Searches used (total over all runs) | |
| Songs scored | 81 of 100 so far; the rest wait for the next day's allowance |
| Accepted | 77 (95%) |
| Accepted from search 1 / needed search 2 | 77 / 0 |
| Average searches per scored song | 1.05 |
| Wrong among accepted | |
| Not accepted: score below 0.80 | 4 |
| Not accepted: version words differ | 0 |
| Not accepted: no results | 0 |
| Accepted from a Topic channel / the artist's own channel / another channel | 65 / 5 / 7 |
| Did YouTube refuse searches for now (429)? How many times? | Yes, 9 of 94 attempts. Each worked after a short wait |
| Did the test pass? | |
