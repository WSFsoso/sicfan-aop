"""Model token accounting, monthly quota checks and cost alerts."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from hub.config import Settings
from hub.models import ModelUsage, User
from hub.observability import log_event


def month_start(now: datetime | None = None) -> datetime:
    moment = now or datetime.now(timezone.utc)
    return moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def monthly_tokens(db: Session, user_id: str, now: datetime | None = None) -> int:
    start = month_start(now)
    total = db.scalar(
        select(func.coalesce(func.sum(ModelUsage.total_tokens), 0)).where(
            ModelUsage.user_id == user_id,
            ModelUsage.created_at >= start,
        )
    )
    return int(total or 0)


def estimated_cost_usd(settings: Settings, tokens: int) -> float:
    price = max(0.0, float(settings.model_price_usd_per_million))
    return round(max(0, tokens) / 1_000_000 * price, 6)


def quota_exceeded(db: Session, settings: Settings, user: User) -> bool:
    quota = int(settings.model_monthly_token_quota or 0)
    if quota <= 0:
        return False
    return monthly_tokens(db, user.id) >= quota


def usage_summary(db: Session, settings: Settings, user: User) -> dict:
    tokens = monthly_tokens(db, user.id)
    quota = int(settings.model_monthly_token_quota or 0)
    cost = estimated_cost_usd(settings, tokens)
    threshold = float(settings.model_cost_alert_usd or 0.0)
    cost_alert = bool(threshold > 0 and cost >= threshold)
    quota_alert = bool(quota > 0 and tokens >= int(quota * 0.8))
    return {
        "month_tokens": tokens,
        "quota_tokens": quota,
        "quota_remaining": max(0, quota - tokens) if quota > 0 else None,
        "quota_exceeded": bool(quota > 0 and tokens >= quota),
        "estimated_cost_usd": cost,
        "cost_alert_threshold_usd": threshold if threshold > 0 else None,
        "cost_alert": cost_alert,
        "quota_alert": quota_alert,
    }


def record_usage(
    db: Session,
    settings: Settings,
    user_id: str,
    *,
    kind: str,
    model: str,
    usage: dict | None,
    conversation_id: str | None = None,
) -> ModelUsage:
    data = usage or {}
    prompt = max(0, int(data.get("prompt_tokens") or 0))
    completion = max(0, int(data.get("completion_tokens") or 0))
    total = max(0, int(data.get("total_tokens") or (prompt + completion)))
    row = ModelUsage(
        user_id=user_id,
        conversation_id=conversation_id,
        kind=kind,
        model=model[:100],
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
    )
    db.add(row)
    db.flush()
    month_tokens = monthly_tokens(db, user_id)
    cost = estimated_cost_usd(settings, month_tokens)
    quota = int(settings.model_monthly_token_quota or 0)
    threshold = float(settings.model_cost_alert_usd or 0.0)
    if (threshold > 0 and cost >= threshold) or (quota > 0 and month_tokens >= int(quota * 0.8)):
        log_event(
            "model.usage_alert",
            user_hash=hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:12],
            month_tokens=month_tokens,
            quota_tokens=quota,
            estimated_cost_usd=cost,
            cost_threshold_usd=threshold,
        )
    return row
