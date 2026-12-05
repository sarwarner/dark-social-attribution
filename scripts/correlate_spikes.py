import argparse
from datetime import timedelta

from common import fail, iso, mad, median, normalize_column, parse_ts, read_csv, to_float, write_json

MIN_POOL = 3
MAD_SCALE = 1.4826


def parse_window(value):
    text = str(value).strip().lower()
    if text.endswith("d"):
        text = text[:-1]
    try:
        days = int(text)
    except ValueError:
        fail(f"invalid --window value: {value}. Use e.g. 14 or 14d")
    if days < 3:
        fail("--window must be at least 3 days")
    return days


def detect_granularity(timestamps):
    gaps = [(b - a).total_seconds() for a, b in zip(timestamps, timestamps[1:]) if b > a]
    step = median(gaps)
    if step is None:
        fail("traffic: need at least two distinct timestamps")
    if step <= 5400:
        return "hourly", 3600
    if 0.9 * 86400 <= step <= 1.5 * 86400:
        return "daily", 86400
    fail(f"traffic: unsupported granularity (median step {step / 3600:.1f}h). Provide hourly or daily rows.")


def bucket_start(ts, granularity):
    if granularity == "hourly":
        return ts.replace(minute=0, second=0, microsecond=0)
    return ts.replace(hour=0, minute=0, second=0, microsecond=0)


def profile_key(ts, granularity):
    day_type = "weekend" if ts.weekday() >= 5 else "weekday"
    if granularity == "hourly":
        return ts.hour, day_type
    return (day_type,)


def robust_baseline(series, index, window, granularity):
    ts = series[index][0]
    key = profile_key(ts, granularity)
    start = ts - window
    pool = [v for t, v in series[:index] if v is not None and t >= start and profile_key(t, granularity) == key]
    if len(pool) < MIN_POOL:
        return None
    center = median(pool)
    spread = mad(pool, center)
    floor = max(1.0, 0.05 * center)
    return center, spread, MAD_SCALE * max(spread, floor)


def merge_windows(spikes, step):
    windows = []
    for spike in spikes:
        ts = spike["_ts"]
        if windows and (ts - windows[-1]["_end"]).total_seconds() <= step:
            current = windows[-1]
            current["_end"] = ts
            current["buckets"] += 1
            current["excess"] += spike["excess"]
            if spike["robust_z"] > current["peak_z"]:
                current["peak_z"] = spike["robust_z"]
                current["peak_at"] = spike["timestamp"]
        else:
            windows.append({
                "_start": ts,
                "_end": ts,
                "buckets": 1,
                "excess": spike["excess"],
                "peak_z": spike["robust_z"],
                "peak_at": spike["timestamp"],
            })
    result = []
    for w in windows:
        result.append({
            "start": iso(w["_start"]),
            "end": iso(w["_end"] + timedelta(seconds=step)),
            "buckets": w["buckets"],
            "excess": round(w["excess"], 2),
            "peak_at": w["peak_at"],
            "peak_z": w["peak_z"],
        })
    return result


def main():
    parser = argparse.ArgumentParser(description="Detect anomalous direct-traffic spikes against a robust rolling baseline.")
    parser.add_argument("--traffic", required=True, help="Hourly or daily traffic CSV")
    parser.add_argument("--metric", default="direct_sessions", help="Column with Direct / (none) sessions")
    parser.add_argument("--conversion", default="signups", help="Column with total conversions, if present")
    parser.add_argument("--window", default="14d", help="Baseline lookback, e.g. 14d")
    parser.add_argument("--threshold", type=float, default=2.5, help="Robust z-score threshold")
    parser.add_argument("--out", help="Output JSON path, stdout if omitted")
    args = parser.parse_args()

    window_days = parse_window(args.window)
    metric = normalize_column(args.metric)
    conversion = normalize_column(args.conversion) if args.conversion else None
    rows, columns = read_csv(args.traffic, required=("timestamp", metric), label="traffic")
    has_conversion = conversion in columns

    parsed = []
    assumed_utc = False
    for line, row in enumerate(rows, start=2):
        try:
            ts, assumed = parse_ts(row.get("timestamp"))
        except ValueError:
            fail(f"traffic: unparseable timestamp on line {line}: {row.get('timestamp')!r}")
        assumed_utc = assumed_utc or assumed
        conv = to_float(row.get(conversion)) if has_conversion else None
        parsed.append((ts, to_float(row.get(metric)), conv))
    parsed.sort(key=lambda r: r[0])

    granularity, step = detect_granularity([r[0] for r in parsed])
    buckets = {}
    for ts, value, conv in parsed:
        slot = buckets.setdefault(bucket_start(ts, granularity), [None, None])
        if value is not None:
            slot[0] = (slot[0] or 0.0) + value
        if conv is not None:
            slot[1] = (slot[1] or 0.0) + conv
    ordered = sorted(buckets.items())
    metric_series = [(t, v[0]) for t, v in ordered]
    conv_series = [(t, v[1]) for t, v in ordered]
    window = timedelta(days=window_days)

    spikes = []
    evaluated = 0
    evaluated_from = None
    observed_total = baseline_total = 0.0
    conv_observed_total = conv_baseline_total = 0.0
    for i, (ts, value) in enumerate(metric_series):
        if value is None:
            continue
        base = robust_baseline(metric_series, i, window, granularity)
        if base is None:
            continue
        center, spread, scale = base
        evaluated += 1
        evaluated_from = evaluated_from or ts
        observed_total += value
        baseline_total += center
        conv_value = conv_series[i][1]
        conv_center = None
        if has_conversion and conv_value is not None:
            conv_base = robust_baseline(conv_series, i, window, granularity)
            conv_center = conv_base[0] if conv_base else None
            if conv_center is not None:
                conv_observed_total += conv_value
                conv_baseline_total += conv_center
        z = (value - center) / scale
        if z < args.threshold:
            continue
        spike = {
            "_ts": ts,
            "timestamp": iso(ts),
            "observed": round(value, 2),
            "baseline": round(center, 2),
            "mad": round(spread, 2),
            "robust_z": round(z, 2),
            "excess": round(value - center, 2),
        }
        if conv_value is not None and conv_center is not None:
            spike["conversions"] = {
                "observed": round(conv_value, 2),
                "baseline": round(conv_center, 2),
                "excess": round(conv_value - conv_center, 2),
            }
        spikes.append(spike)

    if evaluated == 0:
        fail(f"traffic: not enough history to build a baseline. Need at least {MIN_POOL} prior buckets per hour-of-day and day type inside the {window_days}-day window.")

    windows = merge_windows(spikes, step)
    spike_excess = sum(max(0.0, s["excess"]) for s in spikes)
    spike_conv_excess = sum(max(0.0, s["conversions"]["excess"]) for s in spikes if "conversions" in s)
    for spike in spikes:
        del spike["_ts"]

    warnings = []
    if assumed_utc:
        warnings.append("Some traffic timestamps had no timezone offset; UTC was assumed.")
    if granularity == "daily":
        warnings.append("Traffic is daily-only. Intraday lag cannot be resolved and every confidence score is reduced by 25 points.")
    evaluated_days = evaluated * step / 86400
    if evaluated_days < 7:
        warnings.append(f"Only {evaluated_days:.1f} days were evaluated against a baseline; results are indicative only.")
    if not has_conversion:
        warnings.append(f"No '{conversion}' column found; conversion lift is not available.")

    baseline_model = (
        f"rolling {window_days}-day median + MAD of the same hour-of-day and day type (weekday/weekend)"
        if granularity == "hourly"
        else f"rolling {window_days}-day median + MAD of the same day type (weekday/weekend)"
    )
    result = {
        "source": args.traffic,
        "metric": metric,
        "conversion_metric": conversion if has_conversion else None,
        "granularity": granularity,
        "bucket_seconds": step,
        "window_days": window_days,
        "threshold": args.threshold,
        "baseline_model": baseline_model,
        "assumed_utc": assumed_utc,
        "range": {
            "start": iso(metric_series[0][0]),
            "end": iso(metric_series[-1][0] + timedelta(seconds=step)),
            "evaluated_from": iso(evaluated_from),
        },
        "totals": {
            "evaluated_buckets": evaluated,
            "observed": round(observed_total, 2),
            "baseline": round(baseline_total, 2),
            "spike_excess": round(spike_excess, 2),
            "spike_excess_pct_of_baseline": round(100.0 * spike_excess / baseline_total, 2) if baseline_total else None,
            "conversions_observed": round(conv_observed_total, 2) if has_conversion else None,
            "conversions_baseline": round(conv_baseline_total, 2) if has_conversion else None,
            "spike_conversion_excess": round(spike_conv_excess, 2) if has_conversion else None,
        },
        "windows": windows,
        "spikes": spikes,
        "warnings": warnings,
    }
    write_json(result, args.out)


if __name__ == "__main__":
    main()
