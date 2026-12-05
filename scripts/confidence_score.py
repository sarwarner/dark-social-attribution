import argparse
from datetime import timedelta

from common import fail, iso, load_json, median, normalize_column, parse_ts, read_csv, to_float, write_json, write_text

BASE_NEAR = 50
BASE_FAR = 35
NEAR_LIMIT_H = 24.0
BONUS_FAST_SPIKE = 20
BONUS_ENGAGEMENT = 15
BONUS_BRANDED = 15
PENALTY_OVERLAP = 25
PENALTY_CONFOUNDER = 30
PENALTY_DAILY = 25
FAST_SPIKE_FROM_H = 0.25
FAST_SPIKE_TO_H = 3.0
ENGAGEMENT_MULTIPLIER = 2.0
HIGH_INTENT_BOOKMARK_RATE = 0.015
BRANDED_MULTIPLIER = 1.5
CONFOUNDER_LOOKBACK_H = 6.0


def tier(score):
    if score >= 80:
        return "HIGH"
    if score >= 50:
        return "MEDIUM"
    if score >= 25:
        return "LOW"
    return "NOISE"


def load_events(path):
    if not path:
        return []
    rows, _ = read_csv(path, required=("timestamp",), label="events")
    events = []
    for line, row in enumerate(rows, start=2):
        try:
            ts, _ = parse_ts(row.get("timestamp"))
        except ValueError:
            fail(f"events: unparseable timestamp on line {line}: {row.get('timestamp')!r}")
        events.append({
            "_ts": ts,
            "timestamp": iso(ts),
            "label": row.get("label") or row.get("name") or "external event",
            "type": row.get("type") or "unspecified",
        })
    return events


def load_branded(path, column):
    if not path:
        return None
    column = normalize_column(column)
    rows, _ = read_csv(path, required=("timestamp", column), label="branded")
    daily = {}
    for line, row in enumerate(rows, start=2):
        try:
            ts, _ = parse_ts(row.get("timestamp"))
        except ValueError:
            fail(f"branded: unparseable timestamp on line {line}: {row.get('timestamp')!r}")
        value = to_float(row.get(column))
        if value is not None:
            daily[ts.date()] = daily.get(ts.date(), 0.0) + value
    return daily


def branded_lift(daily, post_day):
    prior = [daily[post_day - timedelta(days=d)] for d in range(1, 8) if post_day - timedelta(days=d) in daily]
    after = [daily[post_day + timedelta(days=d)] for d in range(0, 3) if post_day + timedelta(days=d) in daily]
    if len(prior) < 3 or not after:
        return None
    base = median(prior)
    if not base:
        return None
    return max(after) / base


def fmt_ratio(value):
    return f"{value:.1f}x" if value is not None else "n/a"


def score_post(post, ctx):
    drivers = []
    penalties = []
    matches = post["matches"]
    if not matches:
        return 0, ["No anomaly spike inside the attribution horizon"], [], None
    first_lag = post["first_spike_lag_h"]
    score = BASE_NEAR if first_lag <= NEAR_LIMIT_H else BASE_FAR
    if first_lag > NEAR_LIMIT_H:
        drivers.append(f"First spike only after {first_lag:.0f}h (delayed tail)")

    if ctx["granularity"] == "hourly":
        fast = [m for m in matches if m["lag_hours"] <= FAST_SPIKE_TO_H and m["lag_end_hours"] >= FAST_SPIKE_FROM_H]
        if fast:
            score += BONUS_FAST_SPIKE
            best = max(fast, key=lambda m: m["robust_z"])
            drivers.append(f"Spike within 15m-3h of publish (robust z {best['robust_z']})")

    bm_ratio = share_ratio = None
    if post["bookmark_rate"] is not None and ctx["bookmark_median"]:
        bm_ratio = post["bookmark_rate"] / ctx["bookmark_median"]
    if post["share_rate"] is not None and ctx["share_median"]:
        share_ratio = post["share_rate"] / ctx["share_median"]
    if (bm_ratio or 0) > ENGAGEMENT_MULTIPLIER or (share_ratio or 0) > ENGAGEMENT_MULTIPLIER:
        score += BONUS_ENGAGEMENT
        drivers.append(f"Bookmark ratio {fmt_ratio(bm_ratio)} and share ratio {fmt_ratio(share_ratio)} vs. median")
    if post["bookmark_rate"] is not None and post["bookmark_rate"] > HIGH_INTENT_BOOKMARK_RATE:
        drivers.append(f"High-intent bookmark rate {100 * post['bookmark_rate']:.2f}% (> 1.5%)")

    if ctx["branded"] is not None:
        lift = branded_lift(ctx["branded"], post["_ts"].date())
        if lift is not None and lift >= BRANDED_MULTIPLIER:
            score += BONUS_BRANDED
            drivers.append(f"Branded search peak {lift:.1f}x the prior 7-day median")

    if post["nearby_posts"]:
        score -= PENALTY_OVERLAP
        penalties.append(f"Multi-touch ambiguity: {', '.join(post['nearby_posts'])} published within 4h")

    horizon_end = post["_ts"] + timedelta(hours=post["horizon_h"])
    horizon_start = post["_ts"] - timedelta(hours=CONFOUNDER_LOOKBACK_H)
    hits = [e for e in ctx["events"] if horizon_start <= e["_ts"] <= horizon_end]
    if hits:
        score -= PENALTY_CONFOUNDER
        penalties.append("External confounder: " + "; ".join(f"{e['label']} ({e['type']}, {e['timestamp']})" for e in hits))

    if ctx["granularity"] == "daily":
        score -= PENALTY_DAILY
        penalties.append("Daily-only traffic data")

    if not post["nearby_posts"] and not hits:
        drivers.append("Isolated publish window (no competing posts within 4h, no known confounders)")
    return max(0, min(100, score)), drivers, penalties, bm_ratio


def recommendations(ctx, summary, posts):
    recs = []
    dark_share = summary["dark_share_of_spike_excess_pct"]
    if dark_share is None or dark_share >= 30:
        recs.append("Deploy a dedicated clean vanity slug (for example /x or /pod) per channel so dark direct traffic lands on a measurable path.")
    recs.append("Add a single-question \"How did you hear about us?\" field at signup to calibrate dark-social estimates against self-reported attribution.")
    if ctx["granularity"] == "daily":
        recs.append("Export hourly Direct sessions and conversions; daily data hides the 15m-6h response that separates posts from background noise.")
    if ctx["branded"] is None:
        recs.append("Add Google Search Console branded query volume to confirm delayed recall from bookmarks and podcasts.")
    if not ctx["events"]:
        recs.append("Log launches, PR hits, and paid bursts in an external events file so they can be discounted as confounders.")
    if any(p["nearby_posts"] for p in posts):
        recs.append("Space high-intent posts at least 4h apart so each one gets a clean attribution window.")
    if not ctx["has_utm_signups"]:
        recs.append("Record UTM-attributed signups per post (utm_content = post_id) so dark conversion lift can be separated from tracked conversions.")
    return recs


def render_card(report, top):
    s = report["summary"]
    lines = [
        f"**DARK SOCIAL ATTRIBUTION** | {s['analysis_start'][:10]} to {s['analysis_end'][:10]}",
        "",
        f"- Dark lift: **+{s['dark_lift_sessions_pct'] or 0:.1f}%** direct sessions (+{s['dark_lift_sessions']:,.0f})"
        + (f", **+{s['dark_lift_conversions']:,.0f}** conversions outside UTM" if s["dark_lift_conversions"] is not None else ""),
        f"- Median time-to-peak: **{s['median_time_to_peak_h']}h**" if s["median_time_to_peak_h"] is not None else "- Median time-to-peak: n/a",
        f"- Posts analyzed: {s['events_analyzed']} | Anomaly windows: {s['anomaly_windows']}",
        "",
        "| # | Post | Confidence | Peak lag | Dark sessions | Dark conv. |",
        "|---|------|------------|----------|---------------|------------|",
    ]
    for i, p in enumerate(report["posts"][:top], start=1):
        label = p["hook"][:40] or p["post_id"]
        peak = f"+{p['peak_lag_h']:.1f}h" if p["peak_lag_h"] is not None else "n/a"
        conv = f"{p['dark_conversions']:,.0f}" if p["dark_conversions"] is not None else "n/a"
        lines.append(f"| {i} | {label} | {p['tier']} {p['score']} | {peak} | +{p['dark_sessions']:,.0f} | {conv} |")
    lines += ["", "*Probabilistic estimate from temporal correlation, not proof of causation.*"]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Score attribution confidence and compute dark-lift deltas.")
    parser.add_argument("--lags", required=True, help="JSON output of lag_estimator.py")
    parser.add_argument("--events", help="Optional external events CSV (timestamp, label, type)")
    parser.add_argument("--branded", help="Optional branded search CSV")
    parser.add_argument("--branded-column", default="branded_impressions", help="Branded volume column")
    parser.add_argument("--bookmark-median", type=float, help="Author 30-day median bookmark rate (bookmarks / impressions)")
    parser.add_argument("--share-median", type=float, help="Author 30-day median share rate (reposts / impressions)")
    parser.add_argument("--top", type=int, default=5, help="Posts shown in the card")
    parser.add_argument("--out", help="Output JSON path, stdout if omitted")
    parser.add_argument("--export-card", nargs="?", const="-", help="Write a shareable Markdown card to this path, stdout if no path")
    args = parser.parse_args()

    lags = load_json(args.lags, label="lags")
    if "posts" not in lags or "detection" not in lags:
        fail("lags: file is not an output of lag_estimator.py")
    detection = lags["detection"]
    posts = lags["posts"]
    for post in posts:
        post["_ts"], _ = parse_ts(post["timestamp"])

    ctx = {
        "granularity": detection["granularity"],
        "events": load_events(args.events),
        "branded": load_branded(args.branded, args.branded_column),
        "bookmark_median": args.bookmark_median if args.bookmark_median is not None else lags["engagement_medians"]["bookmark_rate"],
        "share_median": args.share_median if args.share_median is not None else lags["engagement_medians"]["share_rate"],
        "has_utm_signups": "utm_signups" in lags.get("posts_columns", []),
    }

    scored = []
    for post in posts:
        score, drivers, penalties, _ = score_post(post, ctx)
        conv_delta = post["allocated_conversions"]
        utm_conv = post["utm_signups"]
        dark_conv = None
        if conv_delta is not None:
            dark_conv = round(max(0.0, conv_delta - (utm_conv or 0.0)), 2)
        pct = round(100.0 * post["allocated_excess"] / post["allocated_baseline"], 1) if post["allocated_baseline"] else None
        primary = post["window_summary"].get(post["primary_window"], {}) if post["primary_window"] else {}
        primary_lags = [m["lag_hours"] for m in post["matches"] if m["window"] == post["primary_window"]]
        scored.append({
            "post_id": post["post_id"],
            "timestamp": post["timestamp"],
            "platform": post["platform"],
            "hook": post["hook"],
            "score": score,
            "tier": tier(score),
            "drivers": drivers,
            "penalties": penalties,
            "primary_window": post["primary_window"],
            "primary_lag_range_h": [min(primary_lags), max(primary_lags) + detection["bucket_seconds"] / 3600] if primary_lags else None,
            "primary_window_excess": primary.get("allocated_excess"),
            "first_spike_lag_h": post["first_spike_lag_h"],
            "peak_lag_h": post["peak_lag_h"],
            "matched_spikes": len(post["matches"]),
            "direct_delta_pct": pct,
            "direct_delta_sessions": post["allocated_excess"],
            "dark_sessions": post["allocated_excess"],
            "conversion_delta": conv_delta,
            "utm_conversions": utm_conv,
            "dark_conversions": dark_conv,
            "utm_sessions": post["utm_sessions"],
            "bookmark_rate": post["bookmark_rate"],
            "share_rate": post["share_rate"],
            "nearby_posts": post["nearby_posts"],
        })
    scored.sort(key=lambda p: (-p["score"], -p["dark_sessions"]))

    totals = detection["totals"]
    spike_excess = totals["spike_excess"] or 0.0
    allocated = sum(p["dark_sessions"] for p in scored)
    conv_excess = totals.get("spike_conversion_excess")
    utm_total = sum(p["utm_conversions"] or 0.0 for p in scored)
    summary = {
        "analysis_start": detection["range"]["evaluated_from"],
        "analysis_end": detection["range"]["end"],
        "granularity": detection["granularity"],
        "baseline_model": detection["baseline_model"],
        "window_days": detection["window_days"],
        "events_analyzed": len(scored),
        "anomaly_windows": len(detection["windows"]),
        "anomaly_buckets": len(lags["unmatched_spikes"]) + len({m["timestamp"] for p in posts for m in p["matches"]}),
        "dark_lift_sessions": round(spike_excess, 2),
        "dark_lift_sessions_pct": totals["spike_excess_pct_of_baseline"],
        "dark_lift_conversions": round(max(0.0, conv_excess - utm_total), 2) if conv_excess is not None else None,
        "utm_conversions_total": round(utm_total, 2) if ctx["has_utm_signups"] else None,
        "excess_attributed_to_posts": round(allocated, 2),
        "excess_unmatched": round(sum(max(0.0, s["excess"]) for s in lags["unmatched_spikes"]), 2),
        "dark_share_of_spike_excess_pct": round(100.0 * allocated / spike_excess, 1) if spike_excess else None,
        "median_time_to_peak_h": lags["median_time_to_peak_h"],
        "timezone": "UTC assumed for some inputs" if detection["assumed_utc"] or lags["posts_assumed_utc"] else "UTC as provided",
    }

    overlaps = []
    seen = set()
    for p in scored:
        if p["nearby_posts"]:
            group = tuple(sorted([p["post_id"], *p["nearby_posts"]]))
            if group not in seen:
                seen.add(group)
                overlaps.append(f"Posts within 4h of each other: {', '.join(group)}")
    start, _ = parse_ts(detection["range"]["evaluated_from"])
    end, _ = parse_ts(detection["range"]["end"])
    for e in ctx["events"]:
        if start - timedelta(hours=CONFOUNDER_LOOKBACK_H) <= e["_ts"] <= end:
            overlaps.append(f"External event: {e['label']} ({e['type']}) at {e['timestamp']}")

    gaps = list(detection.get("warnings", []))
    if lags["posts_assumed_utc"]:
        gaps.append("Some post timestamps had no timezone offset; UTC was assumed.")
    if ctx["branded"] is None:
        gaps.append("No branded search data; branded lift bonus could not be evaluated.")
    if not ctx["events"]:
        gaps.append("No external events file; launches, PR hits, and paid bursts were not discounted.")
    if not ctx["has_utm_signups"]:
        gaps.append("No utm_signups per post; dark conversion lift equals total conversion delta.")
    if ctx["bookmark_median"] is None and ctx["share_median"] is None:
        gaps.append("No impressions/bookmarks/reposts; engagement bonus could not be evaluated.")
    elif args.bookmark_median is None and args.share_median is None:
        gaps.append("Engagement medians come from the posts file, not the author's 30-day history.")
    if len(scored) < 3:
        gaps.append("Fewer than 3 posts; results are indicative only.")

    for post in posts:
        del post["_ts"]

    report = {
        "summary": summary,
        "posts": scored,
        "confounders": overlaps,
        "unmatched_spikes": lags["unmatched_spikes"],
        "data_gaps": gaps,
        "recommendations": recommendations(ctx, summary, scored),
        "lag_profile_excess_by_hour": lags["lag_profile_excess_by_hour"],
    }
    write_json(report, args.out)
    if args.export_card:
        write_text(render_card(report, args.top), args.export_card)


if __name__ == "__main__":
    main()
