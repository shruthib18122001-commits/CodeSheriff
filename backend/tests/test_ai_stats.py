import os
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.api import ai_stats as ai_stats_api
from app.api import me as me_api
from app.core import deps
from app.services import ai_log, ai_stats

NOW = datetime(2026, 12, 23, 15, 30, tzinfo=timezone.utc)


def test_bucket_size_depends_on_window():
    assert ai_stats.bucket_for(1) == "hour"
    assert ai_stats.bucket_for(2) == "hour"
    assert ai_stats.bucket_for(7) == "day"


def test_bucket_starts_cover_the_whole_window():
    days = ai_stats.bucket_starts(NOW - timedelta(days=7), NOW, "day")
    assert days[0] == datetime(2026, 12, 16, tzinfo=timezone.utc)
    assert days[-1] == datetime(2026, 12, 23, tzinfo=timezone.utc)
    assert len(days) == 8

    hours = ai_stats.bucket_starts(NOW - timedelta(days=1), NOW, "hour")
    assert hours[0] == datetime(2026, 12, 22, 15, tzinfo=timezone.utc)
    assert len(hours) == 25


def test_pipeline_filters_window_and_groups_by_bucket():
    since = NOW - timedelta(days=7)
    pipeline = ai_stats.build_pipeline(since, "day")

    assert pipeline[0] == {"$match": {"at": {"$gte": since}}}
    facets = pipeline[1]["$facet"]
    assert set(facets) == {
        "summary", "by_kind", "by_model", "by_feature", "over_time", "over_time_by_kind",
        "error_types", "recent_errors",
    }
    trunc = facets["over_time"][0]["$group"]["_id"]["$dateTrunc"]
    assert trunc["unit"] == "day" and trunc["timezone"] == "UTC"
    # Latency percentiles only count successful calls.
    latency = facets["summary"][0]["$group"]["latency"]["$percentile"]
    assert latency["input"]["$cond"][0] == {"$eq": ["$status", "ok"]}
    assert latency["p"] == [0.5, 0.95]


def test_shape_computes_rates_and_fills_quiet_days():
    since = NOW - timedelta(days=2, hours=12)
    day = datetime(2026, 12, 22, tzinfo=timezone.utc)
    facets = {
        "summary": [{"calls": 10, "errors": 2, "latency": [1200.4, 9000.6], "tokens_in": 500, "tokens_out": 80, "truncated": 1}],
        "by_model": [{"_id": {"model": "m", "kind": "chat"}, "calls": 10, "errors": 2, "latency": [1200, 9000],
                      "tokens_in": 500, "tokens_out": 80, "truncated": 1}],
        "by_feature": [{"_id": {"feature": None, "kind": "chat"}, "calls": 10, "errors": 2, "latency": [None, None],
                        "tokens_in": 0, "tokens_out": 0, "truncated": 0}],
        "by_kind": [{"_id": "chat", "calls": 10, "errors": 2, "latency": [1200, 9000],
                     "tokens_in": 500, "tokens_out": 80, "truncated": 1}],
        "over_time": [{"_id": day, "calls": 10, "errors": 2, "latency": [1200, 9000],
                       "tokens_in": 500, "tokens_out": 80, "truncated": 1}],
        "over_time_by_kind": [{"_id": {"start": day, "kind": "chat"}, "calls": 10, "errors": 2,
                               "latency": [1200, 9000], "tokens_in": 500, "tokens_out": 80, "truncated": 1}],
        "error_types": [{"_id": "timeout", "count": 2}],
        "recent_errors": [{"at": NOW.replace(tzinfo=None), "error_type": "timeout"}],
    }

    result = ai_stats.shape(facets, since, NOW, 3, "day")

    assert result["summary"]["error_rate"] == 0.2
    assert result["summary"]["p50_ms"] == 1200 and result["summary"]["p95_ms"] == 9001
    assert result["by_model"][0]["model"] == "m" and result["by_model"][0]["kind"] == "chat"
    assert result["by_feature"][0]["feature"] == "other" and result["by_feature"][0]["kind"] == "chat"
    assert result["by_feature"][0]["p50_ms"] is None  # every call failed
    assert [b["calls"] for b in result["over_time"]] == [0, 10, 0]
    assert result["over_time"][1]["by_kind"]["chat"]["p95_ms"] == 9000
    assert result["over_time"][0]["by_kind"] == {}
    assert result["by_kind"][0]["kind"] == "chat"
    assert result["error_types"] == [{"error_type": "timeout", "count": 2}]
    assert result["recent_errors"][0]["at"].tzinfo is not None


def test_shape_handles_an_empty_window():
    result = ai_stats.shape({}, NOW - timedelta(days=1), NOW, 1, "hour")
    assert result["summary"]["calls"] == 0 and result["summary"]["error_rate"] == 0.0
    assert all(b["calls"] == 0 for b in result["over_time"])


# --- endpoint ---------------------------------------------------------------


def test_endpoint_reports_disabled_without_mongodb(make_user):
    result = ai_stats_api.get_ai_stats(days=7, _admin=make_user())
    assert result.enabled is False


def test_endpoint_returns_503_when_mongodb_is_unreachable(make_user, monkeypatch):
    monkeypatch.setattr(ai_log.settings, "mongodb_url", "mongodb://down")
    monkeypatch.setattr(ai_stats, "get_stats", MagicMock(side_effect=RuntimeError("no server")))

    with pytest.raises(HTTPException) as exc:
        ai_stats_api.get_ai_stats(days=7, _admin=make_user())
    assert exc.value.status_code == 503


def test_only_admins_pass_the_admin_check(make_user, monkeypatch):
    monkeypatch.setattr(deps.settings, "admin_emails", " Boss@Example.com , other@example.com")

    assert deps.get_admin_user(make_user(email="boss@example.com")).email == "boss@example.com"
    for email in ("someone@example.com", None):
        with pytest.raises(HTTPException) as exc:
            deps.get_admin_user(make_user(email=email))
        assert exc.value.status_code == 403


def test_nobody_is_admin_by_default(make_user, monkeypatch):
    monkeypatch.setattr(deps.settings, "admin_emails", "")
    assert deps.is_admin(make_user()) is False


def test_me_reports_admin_flag(make_user, monkeypatch):
    monkeypatch.setattr(deps.settings, "admin_emails", "octocat@example.com")
    assert me_api.get_me(current_user=make_user()).is_admin is True


# --- against a real MongoDB (7.0+), only when MONGODB_TEST_URL is set ---------


@pytest.mark.skipif(not os.environ.get("MONGODB_TEST_URL"), reason="set MONGODB_TEST_URL to run against MongoDB")
def test_stats_against_real_mongodb(monkeypatch):
    db_name = f"codesheriff_test_{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(ai_log.settings, "mongodb_url", os.environ["MONGODB_TEST_URL"])
    monkeypatch.setattr(ai_log.settings, "mongodb_db", db_name)
    monkeypatch.setattr(ai_log, "_client", None)
    collection = ai_log.get_collection()
    try:
        now = datetime.now(timezone.utc)

        def call(minutes_ago, status="ok", latency=1000, model="nvidia/chat", feature="chat", **extra):
            doc = {"at": now - timedelta(minutes=minutes_ago), "kind": "chat", "model": model,
                   "feature": feature, "status": status, "latency_ms": latency, **extra}
            if status == "error":
                doc.update(error_type="timeout", error="APITimeoutError: Request timed out.")
            return doc

        collection.insert_many([
            *[call(10 + i, latency=1000 + i * 100, tokens_in=100, tokens_out=20) for i in range(9)],
            {"at": now - timedelta(minutes=8), "kind": "embedding", "model": "nvidia/embed",
             "feature": "chat", "status": "ok", "latency_ms": 150, "tokens_in": 4},
            call(5, status="error", latency=90000, feature="lesson_prep"),
            call(3 * 24 * 60, latency=5),  # outside a 1-day window
        ])

        stats = ai_stats.get_stats(days=1)

        assert stats["summary"]["calls"] == 11 and stats["summary"]["errors"] == 1
        assert stats["summary"]["tokens_in"] == 904
        chat = next(k for k in stats["by_kind"] if k["kind"] == "chat")
        assert chat["calls"] == 10 and chat["error_rate"] == 0.1
        assert 1000 <= chat["p50_ms"] <= 1800  # the failed 90s call is excluded
        assert sum(b["by_kind"].get("embedding", {}).get("calls", 0) for b in stats["over_time"]) == 1
        assert {f["feature"] for f in stats["by_feature"]} == {"chat", "lesson_prep"}
        assert sum(b["calls"] for b in stats["over_time"]) == 11
        assert stats["error_types"] == [{"error_type": "timeout", "count": 1}]
        assert stats["recent_errors"][0]["feature"] == "lesson_prep"
        index_names = {i["name"] for i in collection.list_indexes()}
        assert {"at_ttl", "status_at"} <= index_names
    finally:
        client = collection.database.client
        client.drop_database(db_name)
        client.close()
