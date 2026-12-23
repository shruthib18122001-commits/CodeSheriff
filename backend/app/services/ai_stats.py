"""
Summaries of the AI call log (app/services/ai_log.py) for the AI health page.

Everything is computed inside MongoDB by one aggregation: a $match on the
time window, then a $facet that groups the same calls several ways at once
(overall, per kind, per model, per feature, over time, by error type,
latest errors). Kinds are kept apart where latency matters: a chat reply
takes seconds and an embedding a fraction of one, so a latency mixing the
two mostly measures how many embeddings ran.
Latency percentiles use $percentile, which needs MongoDB 7.0 or newer.

Latency percentiles count successful calls only: a call that failed after
hitting a 90s timeout says nothing about how fast the model answers, and
failures are reported separately (error rate, error types).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import pymongo

from app.services import ai_log

STATS_TIMEOUT_SECONDS = 15
RECENT_ERRORS_LIMIT = 10
# Windows up to this many days are charted per hour, longer ones per day.
HOURLY_UP_TO_DAYS = 2

_OK_LATENCY = {"$cond": [{"$eq": ["$status", "ok"]}, "$latency_ms", None]}

METRICS: dict[str, Any] = {
    "calls": {"$sum": 1},
    "errors": {"$sum": {"$cond": [{"$eq": ["$status", "error"]}, 1, 0]}},
    "latency": {"$percentile": {"input": _OK_LATENCY, "p": [0.5, 0.95], "method": "approximate"}},
    "tokens_in": {"$sum": {"$ifNull": ["$tokens_in", 0]}},
    "tokens_out": {"$sum": {"$ifNull": ["$tokens_out", 0]}},
    "truncated": {"$sum": {"$cond": [{"$eq": ["$finish_reason", "length"]}, 1, 0]}},
}


def bucket_for(days: int) -> str:
    return "hour" if days <= HOURLY_UP_TO_DAYS else "day"


def _bucket_start(bucket: str) -> dict:
    return {"$dateTrunc": {"date": "$at", "unit": bucket, "timezone": "UTC"}}


def build_pipeline(since: datetime, bucket: str) -> list[dict]:
    return [
        {"$match": {"at": {"$gte": since}}},
        {
            "$facet": {
                "summary": [{"$group": {"_id": None, **METRICS}}],
                "by_kind": [
                    {"$group": {"_id": "$kind", **METRICS}},
                    {"$sort": {"calls": -1}},
                ],
                "by_model": [
                    {"$group": {"_id": {"model": "$model", "kind": "$kind"}, **METRICS}},
                    {"$sort": {"calls": -1}},
                ],
                "by_feature": [
                    {"$group": {"_id": {"feature": "$feature", "kind": "$kind"}, **METRICS}},
                    {"$sort": {"calls": -1}},
                ],
                "over_time": [
                    {"$group": {"_id": _bucket_start(bucket), **METRICS}},
                    {"$sort": {"_id": 1}},
                ],
                "over_time_by_kind": [
                    {"$group": {"_id": {"start": _bucket_start(bucket), "kind": "$kind"}, **METRICS}},
                ],
                "error_types": [
                    {"$match": {"status": "error"}},
                    {"$group": {"_id": "$error_type", "count": {"$sum": 1}}},
                    {"$sort": {"count": -1}},
                ],
                "recent_errors": [
                    {"$match": {"status": "error"}},
                    {"$sort": {"at": -1}},
                    {"$limit": RECENT_ERRORS_LIMIT},
                    {
                        "$project": {
                            "_id": 0, "at": 1, "kind": 1, "feature": 1, "model": 1,
                            "error_type": 1, "error": 1, "latency_ms": 1,
                        }
                    },
                ],
            }
        },
    ]


def _metrics(group: Optional[dict]) -> dict[str, Any]:
    group = group or {}
    calls = group.get("calls", 0)
    errors = group.get("errors", 0)
    latency = group.get("latency") or [None, None]
    return {
        "calls": calls,
        "errors": errors,
        "error_rate": round(errors / calls, 4) if calls else 0.0,
        "p50_ms": _round(latency[0]),
        "p95_ms": _round(latency[1]),
        "tokens_in": group.get("tokens_in", 0),
        "tokens_out": group.get("tokens_out", 0),
        "truncated": group.get("truncated", 0),
    }


def _round(value) -> Optional[int]:
    return round(value) if isinstance(value, (int, float)) else None


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def bucket_starts(since: datetime, until: datetime, bucket: str) -> list[datetime]:
    """Every hour/day bucket from since to until, so quiet periods chart as zero."""
    if bucket == "hour":
        start, step = since.replace(minute=0, second=0, microsecond=0), timedelta(hours=1)
    else:
        start, step = since.replace(hour=0, minute=0, second=0, microsecond=0), timedelta(days=1)
    out = []
    while start <= until:
        out.append(start)
        start += step
    return out


def shape(facets: dict, since: datetime, until: datetime, days: int, bucket: str) -> dict[str, Any]:
    """Turns the raw $facet output into the API response."""
    by_time = {_as_utc(g["_id"]): g for g in facets.get("over_time", []) if g.get("_id")}
    kinds_by_time: dict[datetime, dict[str, dict]] = {}
    for g in facets.get("over_time_by_kind", []):
        key = g.get("_id") or {}
        if key.get("start") and key.get("kind"):
            kinds_by_time.setdefault(_as_utc(key["start"]), {})[key["kind"]] = _metrics(g)
    return {
        "enabled": True,
        "days": days,
        "bucket": bucket,
        "since": since,
        "summary": _metrics((facets.get("summary") or [None])[0]),
        "by_kind": [{"kind": g["_id"] or "other", **_metrics(g)} for g in facets.get("by_kind", [])],
        "by_model": [
            {"model": g["_id"].get("model"), "kind": g["_id"].get("kind"), **_metrics(g)}
            for g in facets.get("by_model", [])
        ],
        "by_feature": [
            {"feature": g["_id"].get("feature") or "other", "kind": g["_id"].get("kind"), **_metrics(g)}
            for g in facets.get("by_feature", [])
        ],
        "over_time": [
            {"start": start, **_metrics(by_time.get(start)), "by_kind": kinds_by_time.get(start, {})}
            for start in bucket_starts(since, until, bucket)
        ],
        "error_types": [
            {"error_type": g["_id"] or "other", "count": g["count"]} for g in facets.get("error_types", [])
        ],
        "recent_errors": [{**e, "at": _as_utc(e["at"])} for e in facets.get("recent_errors", [])],
    }


def get_stats(days: int, now: Optional[datetime] = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    bucket = bucket_for(days)
    with pymongo.timeout(STATS_TIMEOUT_SECONDS):
        results = list(ai_log.get_collection().aggregate(build_pipeline(since, bucket)))
    return shape(results[0] if results else {}, since, now, days, bucket)
