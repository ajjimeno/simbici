"""The private activity API accepts a subset of RideSession.save's JSON document."""
from __future__ import annotations

import hashlib
import json
import math
import re

WINDOW = 30 * 86400
MAX_UPLOAD = 8 * 1024 * 1024
MAX_STORAGE = 32 * 1024 * 1024
MAX_RIDES = 300
PAGE = 30

SUMMARY = """start distance_m elapsed_s moving_s avg_power max_power paused_s auto_pauses avg_hr max_hr
avg_cadence avg_speed_kmh climbed_m kj np if tss ftp weight_kg workout_scale erg_eased_s""".split()
SAMPLE = "t el ele dist speed power cadence hr grade target seg gear erg_w".split()
INTERVAL = """index planned_s duration_s start_el end_el target_w avg_power max_power compliance avg_hr
max_hr avg_cadence distance_m eased_s score in_range""".split()


def require(condition):
    if not condition:
        raise ValueError("Invalid ride recording")


def number(value):
    require(type(value) in (float, int) and abs(value) < 1e12 and math.isfinite(value))
    return value


def fields(row, numeric, text=()):
    require(isinstance(row, dict))
    out = {}
    for key in numeric:
        if key in row:
            out[key] = None if row[key] is None and key in ("target", "target_w", "compliance", "workout_scale", "score", "in_range") else number(row[key])
    for key in text:
        if key in row and row[key] is not None:
            value = row[key]
            require(isinstance(value, str) and len(value) <= 256 and value.isprintable())
            out[key] = value
    return out


def parse(raw, now, gps):
    doc = json.loads(raw.decode("utf8"))
    require(isinstance(doc, dict))
    src = doc.get("summary")
    summary = fields(src, SUMMARY, ("id", "route_id", "route_name", "workout", "workout_id"))
    require(re.fullmatch(r"[0-9]{8}-[0-9]{6}", summary.get("id", "")))
    require(now - WINDOW < summary.get("start", 0) <= now)
    require(summary.get("distance_m", -1) >= 0 and summary.get("elapsed_s", -1) >= 0)
    if "execution" in src:            # a workout's execution score (execution.py), or null
        ex = src["execution"]
        summary["execution"] = None if ex is None else fields(ex, ("score", "in_range"))
    for key in ("out_and_back", "partial_summary"):
        if key in src:
            require(type(src[key]) is bool)
            summary[key] = src[key]
    if "zones" in src:
        require(isinstance(src["zones"], dict))
        summary["zones"] = {}
        for kind in ("power", "hr"):
            zone = src["zones"].get(kind)
            if zone is None:
                summary["zones"][kind] = None
                continue
            require(isinstance(zone, dict))
            edges, seconds = zone.get("edges"), zone.get("s")
            require(isinstance(edges, list) and isinstance(seconds, list) and len(edges) < 64
                    and len(seconds) == len(edges) + 1)
            clean = {"edges": [number(v) for v in edges], "s": [number(v) for v in seconds]}
            if zone.get("basis") in ("max", "lthr"):
                clean["basis"] = zone["basis"]
            summary["zones"][kind] = clean
    rows = doc.get("samples")
    require(isinstance(rows, list) and 0 < len(rows) <= 43200)
    samples = []
    for row in rows:
        sample = fields(row, SAMPLE, ("eased",))
        require({"t", "el", "dist", "power", "speed", "cadence", "hr", "ele"} <= sample.keys())
        require(all(sample[k] >= 0 for k in ("el", "dist", "power", "speed", "cadence", "hr")))
        require(not samples or sample["el"] >= samples[-1]["el"])
        if "gap" in row:
            require(isinstance(row["gap"], list))
            sample["gap"] = [k for k in ("power", "cadence", "hr") if k in row["gap"]]
        if gps and doc.get("include_gps") is True and ("lat" in row or "lon" in row):
            lat, lon = number(row.get("lat")), number(row.get("lon"))
            require(-90 <= lat <= 90 and -180 <= lon <= 180)
            sample.update(lat=lat, lon=lon)
        samples.append(sample)
    intervals = doc.get("intervals", [])
    require(isinstance(intervals, list) and len(intervals) <= 2000)
    detail = {"samples": samples, "intervals": [fields(i, INTERVAL, ("label", "kind")) for i in intervals]}
    if "source" in doc:
        detail["source"] = fields(doc["source"], (), ("device", "version"))
    head = json.dumps(summary, sort_keys=True, separators=(",", ":"))
    body = json.dumps(detail, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256((head + body).encode()).hexdigest()
    return summary, head, body, digest


def document(row, gps=True):
    detail = json.loads(row["detail"])
    if not gps:
        for sample in detail["samples"]:
            sample.pop("lat", None)
            sample.pop("lon", None)
    return {"id": row["id"], "summary": json.loads(row["summary"]), **detail}
