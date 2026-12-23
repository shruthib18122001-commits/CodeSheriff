"""
AI health: how the app's calls to the AI provider are doing.

  GET /?days=7   calls, error rate, latency and tokens, overall and broken
                 down by model, feature and time (admins only)

Built from the MongoDB AI call log; see app/services/ai_log.py.
"""
import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.core.deps import get_admin_user
from app.models.user import User
from app.services import ai_log, ai_stats

logger = logging.getLogger(__name__)
router = APIRouter()


class Metrics(BaseModel):
    calls: int
    errors: int
    error_rate: float
    p50_ms: Optional[int]
    p95_ms: Optional[int]
    tokens_in: int
    tokens_out: int
    truncated: int


class ModelMetrics(Metrics):
    model: Optional[str]
    kind: Optional[str]


class FeatureMetrics(Metrics):
    feature: str
    kind: Optional[str]


class KindMetrics(Metrics):
    kind: str


class TimeBucket(Metrics):
    start: datetime
    # The same bucket split by kind ("chat", "embedding"); kinds with no calls are absent.
    by_kind: dict[str, Metrics] = {}


class ErrorTypeCount(BaseModel):
    error_type: str
    count: int


class RecentError(BaseModel):
    at: datetime
    kind: Optional[str] = None
    feature: Optional[str] = None
    model: Optional[str] = None
    error_type: Optional[str] = None
    error: Optional[str] = None
    latency_ms: Optional[int] = None


class AiStatsResponse(BaseModel):
    enabled: bool
    days: int
    bucket: Optional[str] = None
    since: Optional[datetime] = None
    summary: Optional[Metrics] = None
    by_kind: list[KindMetrics] = []
    by_model: list[ModelMetrics] = []
    by_feature: list[FeatureMetrics] = []
    over_time: list[TimeBucket] = []
    error_types: list[ErrorTypeCount] = []
    recent_errors: list[RecentError] = []


@router.get("", response_model=AiStatsResponse)
def get_ai_stats(
    days: int = Query(7, ge=1, le=90),
    _admin: User = Depends(get_admin_user),
):
    if not ai_log.enabled():
        return AiStatsResponse(enabled=False, days=days)
    try:
        return ai_stats.get_stats(days)
    except Exception as e:
        logger.exception("Could not read the AI call log")
        raise HTTPException(status_code=503, detail="Couldn't reach MongoDB to read the AI call log") from e
