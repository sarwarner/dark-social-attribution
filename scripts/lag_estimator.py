import argparse
from datetime import timedelta

from common import fail, hours_between, iso, load_json, median, parse_ts, read_csv, to_float, write_json

HOURLY_WINDOWS = (
    ("immediate", 0.0, 1.0, 1.0),
    ("short_tail", 1.0, 6.0, 0.8),
    ("long_tail", 6.0, 48.0, 0.5),
    ("extended_tail", 48.0, 96.0, 0.3),
)
DAILY_WEIGHTS = (1.0, 0.6, 0.3)
PLATFORM_HORIZON_H = {
    "x": 48,
    "twitter": 48,
    "threads": 48,
    "linkedin": 48,
    "substack": 12,
    "newsletter": 12,
    "email": 12,
    "podcast": 96,
    "youtube": 96,
    "discord": 24,
    "telegram": 24,
    "slack": 24,
    "dm": 24,
}
DEFAULT_HORIZON_H = 48
OVERLAP_HOURS = 4.0


def classify(lag_h, granularity, post_day, spike_day):
    if granularity == "daily":
        offset = (spike_day - post_day).days
        return f"day+{offset}", DAILY_WEIGHTS[min(offset, len(DAILY_WEIGHTS) - 1)]
    for name, low, high, weight in HOURLY_WINDOWS:
        if lag_h < high or name == HOURLY_WINDOWS[-1][0]:
            return name, weight
    return HOURLY_WINDOWS[-1][0], HOURLY_WINDOWS[-1][3]


def ratio(numerator, denominator):
    if numerator is None or not denominator:
        return None
    return numerator / denominator


def load_posts(path):
    rows, columns = read_csv(path, required=("post_id", "timestamp"), label="posts")
    posts = []
    assumed_utc = False
    seen = set()
    for line, row in enumerate(rows, start=2):
        try:
            ts, assumed = parse_ts(row.get("timestamp"))
        except ValueError:
            fail(f"posts: unparseable timestamp on line {line}: {row.get('timestamp')!r}")
        assumed_utc = assumed_utc or assumed
        post_id = row.get("post_id") or f"row-{line}"
        if post_id in seen:
            fail(f"posts: duplicate post_id '{post_id}' on line {line}")
        seen.add(post_id)
        platform = (row.get("platform") or "unknown").strip().lower()
        impressions = to_float(row.get("impressions"))
        bookmarks = to_float(row.get("bookmarks"))
        reposts = to_float(row.get("reposts"))
        posts.append({
            "post_id": post_id,
            "_ts": ts,
            "timestamp": iso(ts),
            "platform": platform,
            "hook": (row.get("hook") or "")[:120],
            "horizon_h": PLATFORM_HORIZON_H.get(platform, DEFAULT_HORIZON_H),
            "impressions": impressions,
            "bookmarks": bookmarks,
            "reposts": reposts,
            "replies": to_float(row.get("replies")),
            "utm_sessions": to_float(row.get("utm_sessions")),
            "utm_signups": to_float(row.get("utm_signups")),
            "bookmark_rate": ratio(bookmarks, impressions),
            "share_rate": ratio(reposts, impressions),
        })
    posts.sort(key=lambda p: p["_ts"])
    return posts, columns, assumed_utc


def main():
    parser = argparse.ArgumentParser(description="Map content events to anomaly spikes across decay windows.")
    parser.add_argument("--posts", required=True, help="Content event CSV")
    parser.add_argument("--spikes", required=True, help="JSON output of correlate_spikes.py")
    parser.add_argument("--max-lag", type=float, help="Override attribution horizon in hours for every post")
    parser.add_argument("--out", help="Output JSON path, stdout if omitted")
    args = parser.parse_args()

    detection = load_json(args.spikes, label="spikes")
    if "spikes" not in detection or "granularity" not in detection:
        fail("spikes: file is not an output of correlate_spikes.py")
    granularity = detection["granularity"]
    step = detection["bucket_seconds"]
    posts, columns, posts_assumed_utc = load_posts(args.posts)
    if args.max_lag:
        for post in posts:
            post["horizon_h"] = args.max_lag

    spikes = []
    for spike in detection["spikes"]:
        start, _ = parse_ts(spike["timestamp"])
        spikes.append({**spike, "_start": start, "_end": start + timedelta(seconds=step)})

    for post in posts:
        post["nearby_posts"] = [
            other["post_id"]
            for other in posts
            if other is not post and abs(hours_between(post["_ts"], other["_ts"])) <= OVERLAP_HOURS
        ]
        post["matches"] = []

    unmatched = []
    for spike in spikes:
        candidates = []
        for post in posts:
            if spike["_end"] <= post["_ts"]:
                continue
            lag_start = hours_between(post["_ts"], spike["_start"])
            if lag_start > post["horizon_h"]:
                continue
            lag = max(0.0, lag_start)
            window, weight = classify(lag, granularity, post["_ts"].date(), spike["_start"].date())
            candidates.append((post, lag, hours_between(post["_ts"], spike["_end"]), window, weight))
        if not candidates:
            unmatched.append({k: v for k, v in spike.items() if not k.startswith("_")})
            continue
        total_weight = sum(c[4] for c in candidates)
        excess = max(0.0, spike["excess"])
        conv_excess = max(0.0, spike["conversions"]["excess"]) if "conversions" in spike else None
        for post, lag, lag_end, window, weight in candidates:
            share = weight / total_weight
            post["matches"].append({
                "timestamp": spike["timestamp"],
                "lag_hours": round(lag, 2),
                "lag_end_hours": round(lag_end, 2),
                "window": window,
                "robust_z": spike["robust_z"],
                "share": round(share, 4),
                "baseline": spike["baseline"],
                "excess": spike["excess"],
                "allocated_excess": round(excess * share, 2),
                "allocated_baseline": round(spike["baseline"] * share, 2),
                "allocated_conversions": round(conv_excess * share, 2) if conv_excess is not None else None,
                "competing_posts": [c[0]["post_id"] for c in candidates if c[0] is not post],
            })

    peak_lags = []
    lag_profile = {}
    for post in posts:
        matches = post["matches"]
        windows = {}
        for m in matches:
            w = windows.setdefault(m["window"], {"spikes": 0, "allocated_excess": 0.0})
            w["spikes"] += 1
            w["allocated_excess"] = round(w["allocated_excess"] + m["allocated_excess"], 2)
            if granularity == "hourly":
                key = str(int(m["lag_hours"]))
                lag_profile[key] = round(lag_profile.get(key, 0.0) + m["allocated_excess"], 2)
        post["window_summary"] = windows
        post["allocated_excess"] = round(sum(m["allocated_excess"] for m in matches), 2)
        post["allocated_baseline"] = round(sum(m["allocated_baseline"] for m in matches), 2)
        conv = [m["allocated_conversions"] for m in matches if m["allocated_conversions"] is not None]
        post["allocated_conversions"] = round(sum(conv), 2) if conv else None
        if matches:
            peak = max(matches, key=lambda m: m["allocated_excess"])
            post["first_spike_lag_h"] = min(m["lag_hours"] for m in matches)
            post["last_spike_lag_h"] = max(m["lag_end_hours"] for m in matches)
            post["peak_lag_h"] = peak["lag_hours"]
            post["primary_window"] = max(windows.items(), key=lambda kv: kv[1]["allocated_excess"])[0]
            peak_lags.append(peak["lag_hours"])
        else:
            post["first_spike_lag_h"] = post["last_spike_lag_h"] = post["peak_lag_h"] = None
            post["primary_window"] = None

    bookmark_rates = [p["bookmark_rate"] for p in posts if p["bookmark_rate"] is not None]
    share_rates = [p["share_rate"] for p in posts if p["share_rate"] is not None]
    for post in posts:
        del post["_ts"]

    result = {
        "detection": {k: v for k, v in detection.items() if k != "spikes"},
        "posts_source": args.posts,
        "posts_assumed_utc": posts_assumed_utc,
        "posts_columns": sorted(columns),
        "overlap_hours": OVERLAP_HOURS,
        "engagement_medians": {
            "bookmark_rate": median(bookmark_rates),
            "share_rate": median(share_rates),
        },
        "median_time_to_peak_h": round(median(peak_lags), 2) if peak_lags else None,
        "lag_profile_excess_by_hour": dict(sorted(lag_profile.items(), key=lambda kv: int(kv[0]))),
        "unmatched_spikes": unmatched,
        "posts": posts,
    }
    write_json(result, args.out)


if __name__ == "__main__":
    main()
