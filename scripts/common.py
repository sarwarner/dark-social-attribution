import csv
import json
import re
import statistics
import sys
from datetime import datetime, timezone

PII_COLUMNS = {
    "email",
    "e_mail",
    "mail",
    "email_address",
    "ip",
    "ip_address",
    "ipaddress",
    "client_ip",
    "user_id",
    "userid",
    "uid",
    "customer_id",
    "visitor_id",
    "client_id",
    "phone",
    "phone_number",
    "full_name",
    "first_name",
    "last_name",
}
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")
IPV4_RE = re.compile(r"^\s*(?:\d{1,3}\.){3}\d{1,3}\s*$")


def fail(message, code=2):
    sys.stderr.write(json.dumps({"error": message}) + "\n")
    sys.exit(code)


def normalize_column(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def parse_ts(value):
    raw = str(value).strip()
    if not raw:
        raise ValueError("empty timestamp")
    if re.fullmatch(r"\d{9,11}(\.\d+)?", raw):
        return datetime.fromtimestamp(float(raw), tz=timezone.utc), False
    if raw.endswith(" UTC"):
        raw = raw[:-4] + "+00:00"
    if raw[-1] in "Zz":
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc), True
    return dt.astimezone(timezone.utc), False


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_float(value, default=None):
    if value is None:
        return default
    text = str(value).strip().replace(",", "").replace("_", "")
    if text == "":
        return default
    try:
        return float(text)
    except ValueError:
        return default


def median(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def mad(values, center=None):
    values = [v for v in values if v is not None]
    if not values:
        return None
    c = statistics.median(values) if center is None else center
    return statistics.median([abs(v - c) for v in values])


def hours_between(start, end):
    return (end - start).total_seconds() / 3600.0


def read_csv(path, required=(), label="input"):
    try:
        with open(path, newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames:
                fail(f"{label}: file is empty: {path}")
            mapping = {name: normalize_column(name) for name in reader.fieldnames}
            rows = []
            for row in reader:
                clean = {}
                for key, val in row.items():
                    if key is None:
                        continue
                    clean[mapping[key]] = val.strip() if isinstance(val, str) else val
                rows.append(clean)
    except FileNotFoundError:
        fail(f"{label}: file not found: {path}")
    columns = set(mapping.values())
    pii = sorted(columns & PII_COLUMNS)
    if pii:
        fail(f"{label}: PII columns detected ({', '.join(pii)}). Remove them and pass aggregated counts only.")
    for line, row in enumerate(rows, start=2):
        for key, val in row.items():
            if val and (EMAIL_RE.search(val) or IPV4_RE.match(val)):
                fail(f"{label}: line {line}, column '{key}' contains an email or IP address. Strip PII before analysis.")
    missing = [c for c in required if c not in columns]
    if missing:
        fail(f"{label}: missing required columns: {', '.join(missing)}. Found: {', '.join(sorted(columns))}")
    if not rows:
        fail(f"{label}: no data rows in {path}")
    return rows, columns


def load_json(path, label="input"):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        fail(f"{label}: file not found: {path}")
    except json.JSONDecodeError as exc:
        fail(f"{label}: invalid JSON in {path}: {exc}")


def write_text(text, out):
    if out and out != "-":
        with open(out, "w", encoding="utf-8") as handle:
            handle.write(text if text.endswith("\n") else text + "\n")
    else:
        sys.stdout.write(text if text.endswith("\n") else text + "\n")


def write_json(obj, out):
    write_text(json.dumps(obj, indent=2, ensure_ascii=False), out)
