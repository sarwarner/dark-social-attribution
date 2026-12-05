# dark-social-attribution

A Claude Code [Skill](https://docs.claude.com/en/docs/claude-code/skills) that reconstructs unattributed ("dark social") traffic, branded-search lift, and conversion spikes from indirect time-series signals when UTM tracking under-reports.

Standard UTM attribution systematically undercounts high-intent social distribution (X/Twitter, Discord, Telegram, private Slacks, newsletters, podcasts) where links are stripped, opened in in-app browsers, or searched directly hours later. This skill correlates timestamped content events against baseline traffic anomalies to estimate **dark lift**, **response lag**, and **attribution confidence** — without overclaiming causality.

## Use it

Open Claude Code in this repository and the skill auto-loads from `.claude/skills/`. Then ask, for example:

> How much of my direct traffic last month did my X posts actually drive?

Or invoke it directly:

```
/dark-social-attribution
```

To use it in another project, copy the skill folder there:

```bash
cp -r .claude/skills/dark-social-attribution /path/to/project/.claude/skills/
```

## Recommended environment

Use this skill in **Claude Code — the terminal app or the VS Code extension** — rather than Claude Desktop or claude.ai. The workflow is built around a project directory: it reads local CSV/JSON exports, invokes Python scripts through project-relative paths, and writes intermediate reports to a local working directory. Desktop and web sessions use a different file-access and execution model, so the complete pipeline cannot be guaranteed there.

## What's inside

```
.claude/skills/dark-social-attribution/
├── SKILL.md                      agent instructions and 5-step workflow
├── scripts/
│   ├── common.py                 shared CSV loading, timestamp parsing, PII checks
│   ├── correlate_spikes.py       robust baseline (median + MAD) and anomaly detection
│   ├── lag_estimator.py          post-to-spike lag mapping, overlap-aware allocation
│   └── confidence_score.py       scoring, dark-lift delta, report JSON, shareable card
├── references/
│   ├── attribution_heuristics.md platform decay profiles and scoring weights
│   └── report_template.md        strict output schema
└── examples/                     sample posts, traffic, branded search, external events
```

Scripts use the Python standard library only (no pandas); run them with `python3`.

## Run the pipeline manually

```bash
cd .claude/skills/dark-social-attribution
python3 scripts/correlate_spikes.py --traffic examples/sample_traffic.csv --window 14d --out /tmp/spikes.json
```

```bash
python3 scripts/lag_estimator.py --posts examples/sample_posts.csv --spikes /tmp/spikes.json --out /tmp/lags.json
```

```bash
python3 scripts/confidence_score.py --lags /tmp/lags.json --events examples/sample_events.csv --branded examples/sample_branded.csv --out /tmp/report.json --export-card /tmp/card.md
```

`--export-card` writes a compact Markdown summary you can screenshot and share.

## How it works

1. **Baseline** — rolling median of the same hour-of-day and day type (weekday/weekend) over the prior 14 days; spread via Median Absolute Deviation.
2. **Anomalies** — buckets whose robust z-score is at least 2.5 are flagged as candidate spikes.
3. **Lag mapping** — each post is matched to spikes inside its platform horizon (`immediate` / `short_tail` / `long_tail` / `extended_tail`); excess is split across competing posts so lift is never double counted.
4. **Confidence** — a 0-100 score with bonuses for fast spikes, high bookmark ratios, and branded-search lift, and penalties for overlapping posts, known confounders, and daily-only data.
5. **Dark-lift delta** — `(observed - baseline) - UTM-attributed`.

## Guardrails

- Correlation is not proof; outputs are probabilistic attribution windows.
- The baseline controls for circadian and weekend variance.
- Inputs are rejected if they contain PII (emails, IPs, user IDs); analysis runs on aggregated counts only.

## License

No license file is included yet. Add one before publishing if you intend others to reuse it.
