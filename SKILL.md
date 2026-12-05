---
name: dark-social-attribution
description: Reconstructs unattributed ("dark social") traffic, branded search lift, and conversion spikes from indirect time-series signals (Direct sessions, post timestamps, bookmark ratios, and staggered conversion lags). Use when analyzing social campaign impact where UTM tracking fails or underreports performance, or when the user asks how much traffic or signups a post, thread, newsletter, or podcast really drove.
---

# Dark Social Attribution Engine

## Purpose

Standard UTM attribution systematically undercounts high-intent social distribution, especially on X (Twitter), Discord, Telegram, private Slacks, and podcasts, where links are stripped, opened in in-app browsers, or searched directly hours later.

This skill correlates timestamped content events against hourly or daily baseline traffic anomalies to estimate **dark lift**, **response lag**, and **attribution confidence** without overclaiming causality.

All scripts use the Python standard library only. Run them with `python3`. Script paths below use `${CLAUDE_SKILL_DIR}`, the directory that contains this file.

## Input Requirements

Before running analysis, verify the user has provided at least the two required sources (CSV, JSON, or pasted tables). If data is pasted, write it to CSV files in a working directory first.

1. **Content Event Log (required)**: one row per post, episode, or send.
   - Required columns: `post_id`, `timestamp`
   - Optional columns: `platform` (`x`, `substack`, `newsletter`, `podcast`, `youtube`, `discord`, `telegram`, `slack`, `linkedin`), `hook`, `impressions`, `bookmarks`, `reposts`, `replies`, `utm_sessions`, `utm_signups`
2. **Traffic / Conversion Time-Series (required)**: hourly or daily aggregates.
   - Required columns: `timestamp`, `direct_sessions` (Direct / (none) sessions)
   - Optional columns: `signups` (total conversions of any kind; override the name with `--conversion`)
3. **Branded Search (optional)**: `timestamp`, `branded_impressions` (Google Search Console branded query volume, daily or hourly).
4. **External Events (optional)**: `timestamp`, `label`, `type` for known confounders (Product Hunt launch, PR hit, paid ad burst, newsletter feature).

Column names are normalized to lowercase snake_case. See `examples/` for the exact format.

If timestamps lack timezone metadata, the scripts assume UTC and set `assumed_utc: true`. Flag that assumption in the final report.

## Execution Workflow

Follow this pipeline strictly and in order. Write intermediate JSON to a working directory, never into the skill directory.

0. **Check the Local Setup**

   - Use Claude Code in the project directory so the skill scripts and example files are available.
   - Confirm that Python 3 is available (`python3 --version`) and that the input files are readable.
   - Choose a working directory for intermediate JSON files; do not write them into the skill directory.

1. **Normalize and Validate Inputs**
   - Inspect the files: column names, row counts, first and last timestamps, granularity.
   - Confirm the traffic series covers at least 7 days before the first post. Baseline needs history; posts without prior history cannot be scored reliably.
   - Strip or refuse PII. The scripts exit with an error if columns such as `email`, `ip`, or `user_id`, or email/IP-like values, are present.

2. **Compute Baseline and Detect Anomalies**

   ```
   python3 ${CLAUDE_SKILL_DIR}/scripts/correlate_spikes.py --traffic <traffic.csv> --window 14d --out spikes.json
   ```

   - Baseline: rolling median of the same hour-of-day and day type (weekday or weekend) over the prior window. Spread: Median Absolute Deviation (MAD).
   - A bucket is a candidate spike when its robust z-score `(observed - median) / (1.4826 * MAD)` is at least `2.5` (`--threshold`).
   - Daily-only input is accepted; the output sets `granularity: daily` and every score downstream is penalized.

3. **Estimate Event-to-Spike Lag**

   ```
   python3 ${CLAUDE_SKILL_DIR}/scripts/lag_estimator.py --posts <posts.csv> --spikes spikes.json --out lags.json
   ```

   - Maps each post (`T0`) to candidate spikes inside its platform horizon and labels each match:
     - `immediate`: `T0` to `T0 + 1h` (in-app clicks, stripped referrers)
     - `short_tail`: `T0 + 1h` to `T0 + 6h` (private DMs, group chats, repost cascades)
     - `long_tail`: `T0 + 6h` to `T0 + 48h` (bookmark recall, branded search, desktop follow-up)
     - `extended_tail`: `T0 + 48h` to `T0 + 96h` (podcasts and YouTube only)
   - When several posts compete for one spike, excess is split by window weight so lift is never double counted.

4. **Score Attribution Confidence and Deduct Overlaps**

   ```
   python3 ${CLAUDE_SKILL_DIR}/scripts/confidence_score.py --lags lags.json [--events <events.csv>] [--branded <branded.csv>] --out report.json --export-card card.md
   ```

   - Applies the rubric in `references/attribution_heuristics.md`.
   - Computes **Dark-Lift Delta** per post: `(Observed Metric - Rolling Baseline) - UTM Attributed Metric`.
   - `--export-card` writes a compact Markdown summary that creators can screenshot and share.

5. **Render Report**
   - Read `report.json` and render the final answer strictly with `references/report_template.md`.
   - Show the top 5 signals by score. Use the `drivers`, `confounders`, `data_gaps`, and `recommendations` arrays from `report.json`; do not invent numbers that are not in it.
   - If the user asked for a shareable card, include the contents of `card.md` after the report.

## Analytical Guardrails

- **Correlation is not proof.** Never present estimated dark lift as deterministic fact. Phrase results as probabilistic attribution windows ("likely", "consistent with", "estimated").
- **Account for circadian noise.** Do not attribute predictable weekday morning surges to an overnight post. The baseline already controls for hour-of-day and day type; do not override it by eye.
- **Respect the penalties.** Never raise a score manually. If you disagree with a score, explain why in the Confounders section instead.
- **Privacy first.** Operate strictly on aggregated counts. Never ask for or process emails, raw IP addresses, or user IDs.
- **Small samples.** If fewer than 3 posts or fewer than 7 days of evaluated baseline exist, say the result is indicative only.

## Files

- `scripts/correlate_spikes.py`: baseline modeling and anomaly detection (median + MAD)
- `scripts/lag_estimator.py`: post-to-spike lag mapping and overlap-aware excess allocation
- `scripts/confidence_score.py`: heuristic scoring, dark-lift delta, report JSON, shareable card
- `scripts/common.py`: shared CSV loading, timestamp parsing, PII checks
- `references/attribution_heuristics.md`: platform decay profiles and scoring weights
- `references/report_template.md`: strict output schema
- `examples/`: sample posts, traffic, branded search, and external events
