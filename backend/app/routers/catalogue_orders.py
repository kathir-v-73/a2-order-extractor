"""Catalogue, orders, profiles, and token usage endpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.auth import require_api_key
from backend.app.db import get_db
from backend.app.models import (
    CatalogueAlias,
    CatalogueItem,
    Client,
    Job,
    Order,
    OrderItem,
    UsageLog,
    utcnow,
)
from extraction_core.nlp import normalize_alias_key, normalize_tamil
from extraction_core.profile import load_profile
from extraction_core.retrieval import approve_learned_alias

router = APIRouter(prefix="/api/v1", tags=["catalogue_orders"], dependencies=[Depends(require_api_key)])

PROFILES_DIR = Path(__file__).resolve().parent.parent.parent.parent / "profiles"


class AliasCreateRequest(BaseModel):
    catalogue_item_id: int
    alias_text: str
    correction_id: int | None = None


class AliasPatchRequest(BaseModel):
    alias_text: str | None = None
    verified: bool | None = None


@router.get("/profiles")
def list_profiles():
    profiles = []
    for p in sorted(PROFILES_DIR.glob("*.yaml")):
        prof = load_profile(p)
        profiles.append(prof.model_dump(mode="json"))
    return {"profiles": profiles}


@router.get("/catalogue")
def list_catalogue(profile_name: str = "jewellery", verified: bool | None = None, db: Session = Depends(get_db)):
    client = db.scalar(select(Client).where(Client.profile_name == profile_name))
    if client is None:
        return {"items": [], "aliases": []}

    items = db.scalars(
        select(CatalogueItem).where(CatalogueItem.client_id == client.id).order_by(CatalogueItem.id)
    ).all()
    alias_stmt = (
        select(CatalogueAlias)
        .join(CatalogueItem, CatalogueItem.id == CatalogueAlias.catalogue_item_id)
        .where(CatalogueItem.client_id == client.id)
    )
    if verified is not None:
        alias_stmt = alias_stmt.where(CatalogueAlias.verified.is_(verified))
    aliases = db.scalars(alias_stmt.order_by(CatalogueAlias.id)).all()

    return {
        "items": [
            {
                "id": it.id,
                "english_name": it.english_name,
                "tamil_name": it.tamil_name,
                "tanglish_name": it.tanglish_name,
                "category": it.category,
                "verified": it.verified,
                "source": it.source,
            }
            for it in items
        ],
        "aliases": [
            {
                "id": al.id,
                "catalogue_item_id": al.catalogue_item_id,
                "alias_text": al.alias_text,
                "alias_key": al.alias_key,
                "script": al.script,
                "kind": al.kind,
                "source": al.source,
                "verified": al.verified,
            }
            for al in aliases
        ],
    }


@router.post("/catalogue/aliases")
def create_alias(payload: AliasCreateRequest, db: Session = Depends(get_db)):
    item = db.get(CatalogueItem, payload.catalogue_item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Catalogue item not found")
    alias = approve_learned_alias(
        db,
        catalogue_item_id=payload.catalogue_item_id,
        alias_text=payload.alias_text,
        correction_id=payload.correction_id,
    )
    db.commit()
    return {"id": alias.id, "alias_text": alias.alias_text, "verified": alias.verified, "kind": alias.kind}


@router.patch("/catalogue/aliases/{alias_id}")
def patch_alias(alias_id: int, payload: AliasPatchRequest, db: Session = Depends(get_db)):
    alias = db.get(CatalogueAlias, alias_id)
    if alias is None:
        raise HTTPException(status_code=404, detail="Alias not found")
    if payload.alias_text is not None:
        alias.alias_text = normalize_tamil(payload.alias_text)
        alias.alias_key = normalize_alias_key(alias.alias_text)
    if payload.verified is not None:
        alias.verified = payload.verified
    db.commit()
    return {"id": alias.id, "alias_text": alias.alias_text, "verified": alias.verified}


@router.delete("/catalogue/aliases/{alias_id}")
def delete_alias(alias_id: int, db: Session = Depends(get_db)):
    alias = db.get(CatalogueAlias, alias_id)
    if alias is None:
        raise HTTPException(status_code=404, detail="Alias not found")
    db.delete(alias)
    db.commit()
    return {"deleted": True, "id": alias_id}


@router.get("/orders")
def list_orders(status: str | None = None, db: Session = Depends(get_db)):
    stmt = select(Order).order_by(Order.created_at.desc())
    if status:
        stmt = stmt.where(Order.status == status)
    orders = db.scalars(stmt).all()
    return {
        "orders": [
            {
                "id": o.id,
                "job_id": o.job_id,
                "order_number": o.order_number,
                "customer_name": o.customer_name,
                "order_date": o.order_date.isoformat() if o.order_date else None,
                "language": o.language,
                "status": o.status,
                "overall_confidence": o.overall_confidence,
            }
            for o in orders
        ]
    }


@router.get("/orders/{order_id}")
def get_order_detail(order_id: int, db: Session = Depends(get_db)):
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    items = db.scalars(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.row_order)).all()
    return {
        "order": {
            "id": order.id,
            "job_id": order.job_id,
            "order_number": order.order_number,
            "customer_name": order.customer_name,
            "order_date": order.order_date.isoformat() if order.order_date else None,
            "language": order.language,
            "status": order.status,
            "overall_confidence": order.overall_confidence,
            "notes": order.notes,
        },
        "items": [
            {
                "id": it.id,
                "row_order": it.row_order,
                "raw_line_text": it.raw_line_text,
                "name_en": it.name_en,
                "name_ta": it.name_ta,
                "name_tanglish": it.name_tanglish,
                "category": it.category,
                "qualifier": it.qualifier,
                "purity": it.purity,
                "unit": it.unit,
                "quantity": it.quantity,
                "unit_price": it.unit_price,
                "amount": it.amount,
                "needs_review": it.needs_review,
            }
            for it in items
        ],
    }


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: int, db: Session = Depends(get_db)):
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    order.status = "cancelled"
    db.commit()
    return {"id": order.id, "status": order.status}


@router.get("/usage")
def get_usage_summary(db: Session = Depends(get_db)):
    now = utcnow()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    logs = db.scalars(select(UsageLog).order_by(UsageLog.created_at.desc()).limit(500)).all()
    today_tokens = sum(
        (l.prompt_tokens + l.output_tokens + l.thinking_tokens) for l in logs if l.created_at >= day_start
    )
    today_cost = sum(l.cost for l in logs if l.created_at >= day_start)
    month_tokens = sum(
        (l.prompt_tokens + l.output_tokens + l.thinking_tokens) for l in logs if l.created_at >= month_start
    )
    month_cost = sum(l.cost for l in logs if l.created_at >= month_start)

    by_model: dict[str, dict[str, Any]] = {}
    for l in logs:
        m = by_model.setdefault(l.model, {"tokens": 0, "cost": 0.0, "calls": 0})
        m["tokens"] += l.prompt_tokens + l.output_tokens + l.thinking_tokens
        m["cost"] = round(m["cost"] + l.cost, 6)
        m["calls"] += 1

    jobs = db.scalars(select(Job).order_by(Job.total_cost.desc()).limit(10)).all()
    total_images = sum(j.image_count for j in jobs) or 1
    total_hits = sum(j.cache_hits for j in jobs)

    all_jobs = db.scalars(select(Job)).all()
    total_extractions = len(all_jobs)
    total_tokens_all = sum((l.prompt_tokens + l.output_tokens + l.thinking_tokens) for l in logs)
    total_cost_all = round(sum(l.cost for l in logs), 6)

    return {
        "today_tokens": today_tokens,
        "today_cost": round(today_cost, 6),
        "month_tokens": month_tokens,
        "month_cost": round(month_cost, 6),
        "total_extractions": total_extractions,
        "total_tokens": total_tokens_all,
        "total_cost": total_cost_all,
        "cache_hit_rate": round(total_hits / total_images, 4),
        "by_model": by_model,
        "top_jobs": [
            {"job_id": j.id, "profile": j.profile_name, "tokens": j.total_tokens, "cost": j.total_cost}
            for j in jobs
        ],
        "recent_logs": [
            {
                "id": l.id,
                "job_id": l.job_id,
                "model": l.model,
                "prompt_tokens": l.prompt_tokens,
                "output_tokens": l.output_tokens,
                "cost": l.cost,
                "status": l.status,
                "created_at": l.created_at.isoformat(),
            }
            for l in logs[:100]
        ],
    }
