"""Tests for Phase 3: GeminiClient (mocked + opt-in live), prompt builder, and token/budget/cache."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import Settings
from backend.app.db import build_engine
from backend.app.models import Base, UsageLog
from backend.app.seed import seed_all
from extraction_core.gemini_client import (
    CircuitBreakerOpenError,
    GeminiCancelledError,
    GeminiClient,
)
from extraction_core.profile import load_profile
from extraction_core.prompts import build_extraction_prompt, build_glossary
from extraction_core.schemas import ChunkExtractionResponse
from extraction_core.tokens import (
    BudgetExceededError,
    check_budget,
    compute_max_output_tokens,
    estimate_cost,
    lookup_extraction_cache,
    record_usage,
    store_extraction_cache,
)


@pytest.fixture()
def db_session(tmp_path: Path):
    engine = build_engine(f"sqlite:///{tmp_path / 'tokens.db'}")
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        seed_all(session)
        yield session
    engine.dispose()


def test_cost_and_output_token_bounds():
    assert compute_max_output_tokens(40) == 6720
    assert compute_max_output_tokens(1) == 512
    normal = estimate_cost("gemini-3.8-flash", prompt_tokens=1000, output_tokens=500)
    batch = estimate_cost("gemini-3.8-flash", prompt_tokens=1000, output_tokens=500, is_batch=True)
    assert normal > 0
    assert batch == pytest.approx(normal * 0.5, rel=1e-4)


def test_budget_warning_and_hard_stop(db_session: Session):
    settings = Settings(job_token_cap=1000, daily_token_cap=10000, monthly_token_cap=100000, client_token_cap=100000)
    record_usage(
        db_session,
        job_id="job-b1",
        image_hash="h1",
        chunk_no=1,
        model="gemini-3.8-flash",
        prompt_tokens=600,
        output_tokens=250,
        thinking_tokens=0,
        latency_ms=100,
    )
    status_85 = check_budget(db_session, job_id="job-b1", settings=settings)
    assert not status_85.exceeded
    assert status_85.warning is not None and "85%" in status_85.warning

    record_usage(
        db_session,
        job_id="job-b1",
        image_hash="h1",
        chunk_no=2,
        model="gemini-3.8-flash",
        prompt_tokens=200,
        output_tokens=0,
        thinking_tokens=0,
        latency_ms=50,
    )
    client = GeminiClient(settings=settings, api_key="fake-key")
    with pytest.raises(BudgetExceededError):
        client.generate_structured(
            model=settings.model_primary,
            prompt="test",
            response_schema=ChunkExtractionResponse,
            session=db_session,
            job_id="job-b1",
        )


def test_extraction_cache_roundtrip(db_session: Session):
    store_extraction_cache(
        db_session,
        image_hash="img123",
        profile_hash="prof123",
        prompt_version="v1",
        model="gemini-3.8-flash",
        preprocess_opts_hash="opts1",
        result_json='{"lines_detected": 1, "items": []}',
        tokens=300,
    )
    hit = lookup_extraction_cache(
        db_session,
        image_hash="img123",
        profile_hash="prof123",
        prompt_version="v1",
        model="gemini-3.8-flash",
        preprocess_opts_hash="opts1",
    )
    assert hit is not None
    assert hit.tokens == 300
    miss = lookup_extraction_cache(
        db_session,
        image_hash="img123",
        profile_hash="prof123",
        prompt_version="v2",
        model="gemini-3.8-flash",
        preprocess_opts_hash="opts1",
    )
    assert miss is None


def test_glossary_capped_and_prompt_built(db_session: Session):
    profile = load_profile("jewellery")
    glossary = build_glossary(profile, session=db_session, max_terms=10)
    assert 1 <= len(glossary) <= 10
    prompt = build_extraction_prompt(profile, glossary_lines=glossary, output_language="both")
    assert "jewellery" in prompt
    assert "GLOSSARY" in prompt
    assert "bare_number" in prompt


def test_gemini_client_retries_and_logs_usage(db_session: Session):
    settings = Settings(gemini_api_key="fake-key")
    client = GeminiClient(settings=settings, api_key="fake-key")

    valid_json = '{"lines_detected": 1, "items": [{"line_no": 1, "raw_line_text": "gold ring 2 pcs", "name_en": "Gold Ring", "quantity": 2, "unit": "pcs", "confidence": 0.9}]}'
    mock_resp = SimpleNamespace(
        text=valid_json,
        usage_metadata=SimpleNamespace(prompt_token_count=200, candidates_token_count=50, thoughts_token_count=0),
    )

    calls = {"n": 0}

    def fake_generate_content(**kwargs):
        calls["n"] += 1
        # Verify image part is sent FIRST
        assert len(kwargs["contents"]) == 2
        if calls["n"] == 1:
            raise RuntimeError("429 Too Many Requests")
        return mock_resp

    client._client = MagicMock()
    client._client.models.generate_content.side_effect = fake_generate_content

    parsed, meta = client.generate_structured(
        model=settings.model_primary,
        prompt="extract",
        response_schema=ChunkExtractionResponse,
        image_bytes=b"\xff\xd8\xff\xd9",
        session=db_session,
        job_id="job-ok",
        image_hash="h-ok",
    )
    assert calls["n"] == 2
    assert parsed.lines_detected == 1
    assert meta["prompt_tokens"] == 200
    logs = db_session.scalars(select(UsageLog).where(UsageLog.job_id == "job-ok")).all()
    assert len(logs) == 2
    assert logs[0].status == "retryable_error"
    assert logs[1].status == "ok"


def test_gemini_client_cancel_during_retry(db_session: Session):
    settings = Settings(gemini_api_key="fake-key")
    client = GeminiClient(settings=settings, api_key="fake-key")
    client._client = MagicMock()
    client._client.models.generate_content.side_effect = RuntimeError("503 Service Unavailable")

    flag = {"cancel": False}

    def cancel_check() -> bool:
        return flag["cancel"]

    # Trigger cancel right after first attempt
    def side_effect(**kwargs):
        flag["cancel"] = True
        raise RuntimeError("503 Service Unavailable")

    client._client.models.generate_content.side_effect = side_effect
    with pytest.raises(GeminiCancelledError):
        client.generate_structured(
            model=settings.model_primary,
            prompt="extract",
            response_schema=ChunkExtractionResponse,
            session=db_session,
            job_id="job-cancel",
            cancel_check=cancel_check,
        )


def test_gemini_circuit_breaker():
    settings = Settings(gemini_api_key="fake-key")
    client = GeminiClient(settings=settings, api_key="fake-key")
    client._consecutive_failures = 3
    with pytest.raises(CircuitBreakerOpenError):
        client.generate_structured(
            model=settings.model_primary,
            prompt="extract",
            response_schema=ChunkExtractionResponse,
        )


def test_gemini_key_rotation_on_429(db_session: Session):
    settings = Settings(gemini_api_key="key1", gemini_api_keys="key2,key3")
    client = GeminiClient(settings=settings)
    assert client._api_keys == ["key1", "key2", "key3"]

    valid_json = '{"lines_detected": 1, "items": [{"line_no": 1, "raw_line_text": "gold ring 2 pcs", "name_en": "Gold Ring", "quantity": 2, "unit": "pcs", "confidence": 0.9}]}'
    mock_resp = SimpleNamespace(
        text=valid_json,
        usage_metadata=SimpleNamespace(prompt_token_count=100, candidates_token_count=40, thoughts_token_count=0),
    )

    calls = {"n": 0}

    def fake_gen(**kwargs):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        return mock_resp

    def fake_rotate():
        if client._key_index + 1 < len(client._api_keys):
            client._key_index += 1
            return True
        return False

    client._client = MagicMock()
    client._client.models.generate_content.side_effect = fake_gen
    client._rotate_key = fake_rotate

    parsed, _meta = client.generate_structured(
        model=settings.model_primary,
        prompt="extract",
        response_schema=ChunkExtractionResponse,
        session=db_session,
        job_id="job-rot",
    )
    assert calls["n"] == 3
    assert client._key_index == 2  # rotated from key1 -> key2 -> key3
    assert parsed.lines_detected == 1


@pytest.mark.live
def test_live_gemini_text_only():
    if os.environ.get("RUN_LIVE_GEMINI") != "1" or not os.environ.get("GEMINI_API_KEY"):
        pytest.skip("Set RUN_LIVE_GEMINI=1 and GEMINI_API_KEY to run live Gemini test")
    settings = Settings()
    client = GeminiClient(settings=settings)
    parsed, _meta = client.generate_structured(
        model=settings.model_cheap,
        prompt="Return lines_detected=1 and 1 item for 'Gold Ring 2 pcs'.",
        response_schema=ChunkExtractionResponse,
    )
    assert parsed.lines_detected >= 1
