# DARK SOCIAL ATTRIBUTION REPORT
**Analysis Window:** `<START_DATE>` to `<END_DATE>` | **Baseline Model:** Rolling `<WINDOW>`-day median + MAD, same hour-of-day and day type | **Granularity:** `<hourly | daily>`

## EXECUTIVE SUMMARY
- **Events Analyzed:** `<N>` posts/broadcasts
- **Anomalous Traffic Windows Detected:** `<N>`
- **Estimated Unattributed ("Dark") Lift:** `+<X>%` sessions / `+<Y>` conversions above baseline not captured by UTM parameters
- **Median Time-to-Peak Lag:** `<X>` hours
- **Timezone:** `<UTC as provided | UTC assumed: source timestamps had no offset>`

---

## ATTRIBUTED SIGNAL BREAKDOWN

### 1. `<TIMESTAMP UTC>` | `<POST_ID>`: `<HOOK PREVIEW>`
- **Confidence:** `<HIGH | MEDIUM | LOW | NOISE>` (`<SCORE>/100`)
- **Primary Lag Window:** `+<MIN_LAG>h` to `+<MAX_LAG>h` (`<window label>`)
- **Direct Traffic Delta:** `+<X>%` vs. hourly baseline (`+<N>` sessions)
- **Conversion Delta:** `+<N>` total (`<M>` captured via UTM | **`<N-M>` estimated dark lift**)
- **Signal Drivers:** `<drivers from report.json, joined with semicolons>`

Repeat for the top 5 signals by score. Omit posts in the `NOISE` tier unless fewer than 5 posts scored higher.

---

## CONFOUNDERS & BLIND SPOTS
- **Overlapping Events:** `<posts published within 4h of each other, external events inside attribution windows>`
- **Unmatched Spikes:** `<spikes with no candidate post, with timestamps>`
- **Data Gaps:** `<items from data_gaps in report.json>`

## INSTRUMENTATION RECOMMENDATIONS
1. `<recommendation from report.json>`
2. `<recommendation from report.json>`

---
*Estimates are probabilistic attribution windows based on temporal correlation, not proof of causation.*
