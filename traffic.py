"""Request telemetry. Controller-side Prometheus reader, no open monitoring port."""
import math
from pathlib import Path
import re
import sys

# Ship a pinned, unmodified, pure-Python wheel with its LICENSE and NOTICE. The
# remote runner does not import it and never transmits arbitrary scrape labels.
_WHEEL = str(Path(__file__).resolve().parent/"vendor/prometheus_client-0.26.0-py3-none-any.whl")
sys.path.insert(0, _WHEEL)
try:
    from prometheus_client.parser import text_string_to_metric_families
finally:
    sys.path.remove(_WHEEL)

WINDOWS = {"1m":60, "5m":300, "15m":900}
FAMILIES = ("http_server_request_duration_seconds", "http_server_requests_seconds",
            "http_request_duration_seconds", "http_requests")
GAUGES = {
    "requests":"count", "duration_seconds_sum":"totalMs", "duration_seconds_min":"minMs",
    "duration_seconds_max":"maxMs", "duration_seconds_p95":"p95", "slow_requests":"slow",
}


def read_samples(text):
    totals, gauges, endpoints = {}, {}, {}
    for family in text_string_to_metric_families(text):
        for point in family.samples:
            metric, labels, value = point.name, point.labels, point.value
            if not (math.isfinite(value) and 0 <= value < 1e18):
                raise ValueError("invalid sample")
            if not labels:
                totals[metric] = value
                continue
            window = labels.get("window")
            if window not in WINDOWS:
                continue
            if metric == "cloudship_http_slow_max_seconds":
                method, op = labels.get("method"), labels.get("operation")
                if (set(labels)=={"method","operation","window"} and method in
                        ("GET","POST","PUT","PATCH","HEAD","DELETE","OPTIONS")
                        and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,47}",op) and 1 <= value <= 86400):
                    endpoints.setdefault(window,[]).append(dict(method=method,op=op,ms=value*1000))
                continue
            key = GAUGES.get(metric.removeprefix("cloudship_http_"))
            if not key or set(labels)!={"window"} or not metric.startswith("cloudship_http_"):
                continue
            group = gauges.setdefault(window,{})
            if key in group:
                raise ValueError("duplicate gauge")
            group[key] = value if key in ("count","slow") else value*1000
    return totals, gauges, endpoints


def direct(fields, top):
    """Never synthesize extrema from a mean, P95 or a histogram bucket."""
    count = fields.get("count")
    if count is None or count != int(count) or count > 1e14:
        return None
    if count == 0:
        return {"count":0,"slow":0,"source":"window"}
    slow = fields.get("slow")
    if slow is not None and (slow > count or slow != int(slow)):
        return None
    lo, hi = fields.get("minMs",0), fields.get("maxMs",86400000)
    if not 0 <= lo <= hi <= 86400000:
        return None
    for key, factor in (("totalMs",count), ("p95",1)):
        if key in fields and not lo-1e-6 <= fields[key]/factor <= hi+1e-6:
            return None
    if slow is not None and ((slow == 0 and lo >= 1000) or (slow > 0 and hi < 1000)
                             or (slow == 0 and "maxMs" in fields and hi >= 1000)):
        return None
    row = dict(fields,source="window")
    valid = [item for item in top if lo <= item["ms"] <= hi+1e-6]
    if valid and slow != 0:
        row["top"] = sorted(valid,key=lambda x:-x["ms"])[:5]
    return row


def derive(totals, previous, stamp):
    """Window deltas from common cumulative HTTP counters. Require full coverage."""
    for metric in FAMILIES:
        key = metric + ("_total" if metric=="http_requests" else "_count")
        if key in totals:
            break
    else:
        return {}, {}
    count, seconds = totals[key], totals.get(metric+"_sum")
    if count != int(count):
        return {}, {}
    identity = [metric,totals.get("process_start_time_seconds"),seconds is not None]
    points = list(previous.get("points",[])) if previous.get("identity")==identity else []
    if points:
        last, old_count, old_seconds = points[-1]
        if (not 0 < stamp-last <= 90 or old_count > count or
                (seconds is not None and seconds < old_seconds)):
            points = []
    points.append([stamp,count,seconds])
    points = [p for p in points if p[0] >= stamp-990][-64:]
    derived = {}
    for window, duration in WINDOWS.items():
        boundary = stamp-duration
        for left,right in zip(points,points[1:]):
            if not left[0] <= boundary < right[0]:
                continue
            fraction = (boundary-left[0])/(right[0]-left[0])
            def delta(k):
                return points[-1][k] - left[k] - (right[k]-left[k])*fraction
            n = delta(1)
            row = dict(count=n,source="counter")
            if n > 0 and seconds is not None:
                row["totalMs"] = delta(2)*1000
            derived[window] = row
            break
    return derived, {"identity":identity,"points":points}


def collect(report, previous, stamp):
    stats = dict(report.get("stats",{}))
    raw = report.get("metrics","")
    if report.get("health") != "up" or not raw or not isinstance(raw,str) or len(raw)>32768:
        return stats
    try:
        totals, gauges, endpoints = read_samples(raw)
        windows, series = derive(totals, previous.get("_series",{}), stamp)
        for window, fields in gauges.items():
            row = direct(fields,endpoints.get(window,[]))
            if row is not None:
                windows[window] = row
        if windows:
            stats["windows"] = windows
        if series:
            stats["_series"] = series
    except (ValueError, TypeError, IndexError, OverflowError, KeyError, AssertionError):
        # Invalid or unsupported optional telemetry must not affect the health probe.
        pass
    return stats

