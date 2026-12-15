"""Token budgeting, pricing, extraction cache, and usage logging."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.config import Settings, get_settings
from backend.app.models import ExtractionCache, UsageLog, utcnow

PRICING_PATH = Path(__file__).resolve().parent.parent / "config" / "pricing.yaml"


class BudgetExceededError(RuntimeError):
    """Raised before a paid API call when a token cap is reached."""


@dataclass
class BudgetStatus:
    """Current budget consumption and warning state."""

    job_tokens: int
    daily_tokens: int
    monthly_tokens: int
    client_tokens: int
    warning: str | None = None
    exceeded: bool = False


def load_pricing(pricing_path: Path = PRICING_PATH) -> dict[str, Any]:
    """Load editable token pricing from config/pricing.yaml."""
    if not pricing_path.exists():
        return {"currency": "USD", "batch_discount_percent": 50.0, "models": {}}
    data = yaml.safe_load(pricing_path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {"currency": "USD", "models": {}}


def compute_max_output_tokens(expected_lines: int = 40) -> int:
    """Compute bounded max_output_tokens (~140 tokens/line + 20% headroom, min 512)."""
    lines = max(1, expected_lines)
    if lines <= 5:
        return max(512, int(math.ceil(lines * 140 * 1.20)))
    return max(2048, int(math.ceil(lines * 140 * 1.20)))


def estimate_cost(
    model: str,
    prompt_tokens: int,
    output_tokens: int,
    thinking_tokens: int = 0,
    is_batch: bool = False,
    pricing_path: Path = PRICING_PATH,
) -> float:
    """Calculate USD cost for a call using config/pricing.yaml."""
    pricing = load_pricing(pricing_path)
    models = pricing.get("models", {})
    rates = models.get(model) or models.get("gemini-3.8-flash") or {
        "input_per_1m": 0.15,
        "output_per_1m": 0.60,
        "thinking_per_1m": 0.60,
    }
    cost = (
        (prompt_tokens / 1_000_000.0) * float(rates.get("input_per_1m", 0.0))
        + (output_tokens / 1_000_000.0) * float(rates.get("output_per_1m", 0.0))
        + (thinking_tokens / 1_000_000.0) * float(rates.get("thinking_per_1m", rates.get("output_per_1m", 0.0)))
    )
    if is_batch:
        discount = float(pricing.get("batch_discount_percent", 50.0)) / 100.0
        cost *= max(0.0, 1.0 - discount)
    return round(cost, 6)


def check_budget(
    session: Session | None,
    job_id: str | None = None,
    client_id: int | None = None,
    settings: Settings | None = None,
) -> BudgetStatus:
    """Check job, daily, monthly, and client token budgets before a paid call."""
    cfg = settings or get_settings()
    if session is None:
        return BudgetStatus(job_tokens=0, daily_tokens=0, monthly_tokens=0, client_tokens=0)

    now = utcnow()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    def _sum_tokens(stmt) -> int:
        val = session.scalar(stmt)
        return int(val or 0)

    total_expr = func.coalesce(UsageLog.prompt_tokens, 0) + func.coalesce(UsageLog.output_tokens, 0) + func.coalesce(UsageLog.thinking_tokens, 0)

    job_tokens = _sum_tokens(select(func.sum(total_expr)).where(UsageLog.job_id == job_id)) if job_id else 0
    daily_tokens = _sum_tokens(select(func.sum(total_expr)).where(UsageLog.created_at >= day_start))
    monthly_tokens = _sum_tokens(select(func.sum(total_expr)).where(UsageLog.created_at >= month_start))
    client_tokens = 0
    if client_id is not None:
        from backend.app.models import Job

        client_job_ids = select(Job.id).where(Job.client_id == client_id)
        client_tokens = _sum_tokens(select(func.sum(total_expr)).where(UsageLog.job_id.in_(client_job_ids)))

    checks = [
        ("job", job_tokens, cfg.job_token_cap),
        ("daily", daily_tokens, cfg.daily_token_cap),
        ("monthly", monthly_tokens, cfg.monthly_token_cap),
        ("client", client_tokens, cfg.client_token_cap),
    ]

    warnings: list[str] = []
    for label, used, cap in checks:
        if cap > 0 and used >= cap:
            return BudgetStatus(
                job_tokens=job_tokens,
                daily_tokens=daily_tokens,
                monthly_tokens=monthly_tokens,
                client_tokens=client_tokens,
                warning=f"{label} token cap reached ({used}/{cap})",
                exceeded=True,
            )
        if cap > 0 and used >= 0.8 * cap:
            warnings.append(f"{label} budget at {int((used / cap) * 100)}% ({used}/{cap})")

    return BudgetStatus(
        job_tokens=job_tokens,
        daily_tokens=daily_tokens,
        monthly_tokens=monthly_tokens,
        client_tokens=client_tokens,
        warning="; ".join(warnings) if warnings else None,
        exceeded=False,
    )


def record_usage(
    session: Session | None,
    *,
    job_id: str | None,
    image_hash: str | None,
    chunk_no: int,
    model: str,
    prompt_tokens: int,
    output_tokens: int,
    thinking_tokens: int,
    latency_ms: int,
    status: str = "ok",
    is_batch: bool = False,
) -> float:
    """Compute cost and insert a usage_log row if a DB session is provided."""
    cost = estimate_cost(
        model=model,
        prompt_tokens=prompt_tokens,
        output_tokens=output_tokens,
        thinking_tokens=thinking_tokens,
        is_batch=is_batch,
    )
    if session is not None:
        session.add(
            UsageLog(
                job_id=job_id,
                image_hash=image_hash,
                chunk_no=chunk_no,
                model=model,
                prompt_tokens=prompt_tokens,
                output_tokens=output_tokens,
                thinking_tokens=thinking_tokens,
                cost=cost,
                latency_ms=latency_ms,
                status=status,
            )
        )
        session.flush()
    return cost


def lookup_extraction_cache(
    session: Session | None,
    *,
    image_hash: str,
    profile_hash: str,
    prompt_version: str,
    model: str,
    preprocess_opts_hash: str,
) -> ExtractionCache | None:
    """Fetch a cached raw JSON extraction if all cache key components match."""
    if session is None:
        return None
    entry = session.scalar(
        select(ExtractionCache).where(
            ExtractionCache.image_hash == image_hash,
            ExtractionCache.profile_hash == profile_hash,
            ExtractionCache.prompt_version == prompt_version,
            ExtractionCache.model == model,
            ExtractionCache.preprocess_opts_hash == preprocess_opts_hash,
        )
    )
    if entry is not None:
        entry.last_used_at = utcnow()
        session.flush()
    return entry


def store_extraction_cache(
    session: Session | None,
    *,
    image_hash: str,
    profile_hash: str,
    prompt_version: str,
    model: str,
    preprocess_opts_hash: str,
    result_json: str,
    tokens: int,
) -> None:
    """Insert or update an extraction_cache entry."""
    if session is None:
        return
    existing = lookup_extraction_cache(
        session,
        image_hash=image_hash,
        profile_hash=profile_hash,
        prompt_version=prompt_version,
        model=model,
        preprocess_opts_hash=preprocess_opts_hash,
    )
    if existing is not None:
        existing.result_json = result_json
        existing.tokens = tokens
        existing.last_used_at = utcnow()
    else:
        session.add(
            ExtractionCache(
                image_hash=image_hash,
                profile_hash=profile_hash,
                prompt_version=prompt_version,
                model=model,
                preprocess_opts_hash=preprocess_opts_hash,
                result_json=result_json,
                tokens=tokens,
            )
        )
    session.flush()


def hash_text(text: str) -> str:
    """Deterministic SHA-256 hash of a text string."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
