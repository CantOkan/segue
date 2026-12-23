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
| Did Google accept the redirect `.../api/connect/youtube/callback`? If not, did `--root-redirect` work? | |
| Did Personal mode accept the scope, or was Testing mode needed? | |
| Does the Google account have a YouTube channel? | |
| Did both sign-ins print the account name? | |

## Write trial (Step 4)

| Question | Answer |
|---|---|
| Did `--dry-run` choose one " - Topic" video, one other video and a third? | |
| Playlist order printed by the script | |
| Response to the repeated A (accepted or rejected, and the reason) | |
| Script's final allowance count (units, searches) | |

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
| Date signed in | |
| Date to run the check (sign-in date + 8 days) | |
| Did the refresh work? | |

## Search trial

Run `cd trial && uv run search.py`, open `trial/out/review.csv`, mark wrong ones with `x`, then run `uv run search.py --result`. Counts only: no titles.

| Question | Answer |
|---|---|
| Searches used (total over all runs) | |
| Accepted (needs at least 80 of 100) | |
| Wrong among accepted (needs at most 1) | |
| Not accepted: score below 0.80 | |
| Not accepted: version words differ | |
| Not accepted: no results | |
| Accepted from a Topic channel / the artist's own channel / another channel | |
| Did the test pass? | |
| If rules were adjusted: how many songs were added to `CASES`, and the counts after rerunning with `--offline` | |

## Search trial, second sample (likes 101 to 200, artist-first)

Run `cd trial && uv run search.py --older`, open `trial/out/older/review.csv`, mark wrong ones with `x`, then run `uv run search.py --older --result`. The test passes with at least 80% of the scored songs accepted and at most 1 wrong. Counts only: no titles.

| Question | Answer |
|---|---|
| Searches used (total over all runs) | |
| Songs scored | |
| Accepted | |
| Accepted from search 1 / needed search 2 | |
| Average searches per scored song | |
| Wrong among accepted | |
| Not accepted: score below 0.80 | |
| Not accepted: version words differ | |
| Not accepted: no results | |
| Accepted from a Topic channel / the artist's own channel / another channel | |
| Did YouTube refuse searches for now (429)? How many times? | |
| Did the test pass? | |
