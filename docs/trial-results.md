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
| Are both songs in Liked Music, with the second one on top? | Yes | Both are there (seen by the owner); which one was on top was not noted |
| Does this depend on a YouTube Music setting for likes from YouTube? | Record the answer | |
| Is "Segue trial" there, in the order A, C, B? | Yes | It is there (seen by the owner); the order was checked through the API |
| Was the repeated A accepted? | Record the answer | Yes |
| Does usage in Google Cloud match the script's count? | Yes, or record the real costs | |

## Cleanup (Step 6)

| Question | Answer |
|---|---|
| Did `--undo` remove both likes and the playlist? | Yes, checked through the API |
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
| Searches used (total over all runs) | 100 saved, a few more refused |
| Accepted (needs at least 80 of 100) | 95 of 100 with the final rules |
| Wrong among accepted (needs at most 1) | 0 with the final rules, by reading every pair. The owner had rejected 2 matches of an earlier run; both now go to review |
| Not accepted: score below 0.80 | 0 |
| Not accepted: version words differ | 4 |
| Not accepted: no results | 1 |
| Accepted from a Topic channel / the artist's own channel / another channel | 47 / 24 / 24 |
| Did the test pass? | Yes |
| If rules were adjusted: how many songs were added to `CASES`, and the counts after rerunning with `--offline` | Adjusted twice; the counts above are from the final rules |

## Search trial, second sample (likes 101 to 200, artist-first)

Run `cd trial && uv run search.py --older`, open `trial/out/older/review.csv`, mark wrong ones with `x`, then run `uv run search.py --older --result`. The test passes with at least 80% of the scored songs accepted and at most 1 wrong. Counts only: no titles.

| Question | Answer |
|---|---|
| Searches used (total over all runs) | 108 successful, some more refused |
| Songs scored | 100 of 100 |
| Accepted | 96 |
| Accepted from search 1 / needed search 2 | 95 / 1 |
| Average searches per scored song | 1.08 |
| Wrong among accepted | 0 with the final rules, by reading every pair. The owner had rejected 2 matches of an earlier run |
| Not accepted: score below 0.80 | 3 |
| Not accepted: other channel below 0.90 | 1 |
| Not accepted: version words differ | 0 |
| Not accepted: no results | 0 |
| Accepted from a Topic channel / the artist's own channel / another channel | 79 / 8 / 9 |
| Did the test pass? | Yes |

## Search trial, third sample (likes 201 to 259, artist-first)

Songs the rules had never seen, searched on 2026-12-24 until the day's searches ran out.

| Question | Answer |
|---|---|
| Songs scored | 59 |
| Accepted | 59 |
| Accepted from search 1 / needed search 2 | 53 / 6 |
| Average searches per scored song | 1.10 |
| Wrong among accepted | 0, by reading every pair |
| Accepted from a Topic channel / the artist's own channel / another channel | 43 / 4 / 12 |

Over samples two and three, 14 of 159 songs needed a second search: 1 in 11.

## How the daily search limit really behaves

YouTube reports it as HTTP 429 with the reason `rateLimitExceeded`, the same words as for a short overload. Only the error details name it: `quota_unit` is `1/d/{project}` and the limit is `defaultSearchListPerDayPerProject`, 100.

| Day | Successful searches | First refusal after |
|---|---|---|
| 2026-12-22 | 98 | 5, then 92 |
| 2026-12-23 | 85, stopped by the script's own count | 76 |
| 2026-12-24 | 90, then 13 refusals in a row over 18 minutes | 79 |

- Near the end, some searches still get through between refusals.
- On 2026-12-24 the 90th success was about the 104th attempt, so refused attempts seem to count as well.
- The estimate therefore plans with 92 searches a day that work, and a second search for 1 song in 10.
