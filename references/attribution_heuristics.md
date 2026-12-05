# Attribution Heuristics and Scoring Weights

These rules are implemented in `scripts/lag_estimator.py` and `scripts/confidence_score.py`. Keep this file and the scripts in sync.

## 1. Platform Decay Profiles

| Platform | Attribution horizon | Typical shape |
|---|---|---|
| `x`, `twitter`, `threads`, `linkedin` | 48h | In-app click peak `15m - 90m`; dark ripple (screenshots in Telegram, Discord, Slack) `1h - 8h`; bookmark-to-conversion tail `12h - 36h` |
| `substack`, `newsletter`, `email` | 12h | Sharp spike `10m - 120m` after send; steep decay after `6h` |
| `podcast`, `youtube` | 96h | Broad plateau `24h - 96h`; needs branded search lift to separate from noise |
| `discord`, `telegram`, `slack`, `dm` | 24h | Short burst inside the first `6h` |
| anything else | 48h | Treated like X |

High-intent indicator: `bookmarks / impressions > 1.5%` correlates with delayed direct and branded search traffic.

## 2. Lag Windows and Allocation Weights

Hourly data:

| Window | Lag from `T0` | Weight |
|---|---|---|
| `immediate` | `0h - 1h` | 1.0 |
| `short_tail` | `1h - 6h` | 0.8 |
| `long_tail` | `6h - 48h` | 0.5 |
| `extended_tail` | `48h - 96h` | 0.3 |

Daily data: `day+0` weight 1.0, `day+1` weight 0.6, `day+2` and later weight 0.3.

A spike bucket matches a post when the bucket ends after `T0` and starts no later than `T0 + horizon`. When several posts match one spike, the spike's excess sessions and excess conversions are split proportionally to their weights.

## 3. Confidence Score Rubric (0 - 100)

Base score:

- `50` when the post's first matched spike starts within `24h` of `T0`.
- `35` when the first matched spike starts later than `24h` (long-horizon platforms only).
- `0` when no spike matches; the post is `NOISE`.

Adjustments:

| Points | Condition |
|---|---|
| +20 | A matched spike overlaps `T0 + 15m` to `T0 + 3h` and data is hourly |
| +15 | `bookmarks / impressions` or `reposts / impressions` is more than `2.0x` the median across the posts file (proxy for the author's 30-day median; override with `--bookmark-median` and `--share-median`) |
| +15 | Branded search peak in `T0` day to `T0 + 2` days is at least `1.5x` the median of the 7 prior days |
| -25 | Another post published within `4h` of `T0` (multi-touch ambiguity) |
| -30 | Known external confounder between `T0 - 6h` and `T0 + horizon` |
| -25 | Input traffic is daily-only (no hourly resolution) |

The final score is clamped to `0 - 100`.

## 4. Verdict Tiers

| Score | Tier | Meaning |
|---|---|---|
| `80 - 100` | **HIGH** | Primary driver candidate; strong temporal and engagement alignment |
| `50 - 79` | **MEDIUM** | Probable contributor; partial overlap or delayed tail |
| `25 - 49` | **LOW** | Weak signal; noisy baseline or competing events |
| `0 - 24` | **NOISE** | Indistinguishable from baseline variance |

## 5. Dark-Lift Delta

- Sessions: Direct / (none) excess above baseline is unattributed by definition, so `dark_sessions = allocated excess direct sessions`.
- Conversions: `dark_conversions = max(0, allocated excess conversions - utm_signups)`.
- Report-level dark lift percent: `sum of spike excess / sum of baseline over the evaluated range * 100`.
