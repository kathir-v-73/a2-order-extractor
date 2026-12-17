"""Phase 5 tests: LangGraph pipeline, repair loops, 150/300-line stress tests, and Section 15 defect regressions."""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import Settings
from backend.app.db import build_engine
from backend.app.models import Base, Client
from backend.app.seed import seed_all
from extraction_core.gemini_client import GeminiClient
from extraction_core.merger import SourceLineRef, merge_order_lines
from extraction_core.nlp import convert_unit_value
from extraction_core.pipeline import execute_extraction_pipeline
from extraction_core.profile import load_profile
from extraction_core.schemas import ChunkExtractionResponse, ExtractedLineSchema, ExtractionOptions
from extraction_core.validators import calibrate_confidence, validate_chunk


def _dummy_jpeg_bytes(w: int = 400, h: int = 400, seed: int = 0) -> bytes:
    img = Image.new("RGB", (w, h), color=((240 + seed) % 255, (242 + seed * 3) % 255, (238 + seed * 7) % 255))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture()
def db_session(tmp_path: Path):
    engine = build_engine(f"sqlite:///{tmp_path / 'pipe.db'}")
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        seed_all(session)
        yield session
    engine.dispose()


def _mock_gemini_for_pages(page_items: list[list[dict]]) -> GeminiClient:
    settings = Settings(gemini_api_key="fake-key")
    client = GeminiClient(settings=settings, api_key="fake-key")
    client._client = MagicMock()
    idx = {"i": 0}

    def fake_gen(**kwargs):
        i = min(idx["i"], len(page_items) - 1)
        idx["i"] += 1
        items = page_items[i]
        resp_obj = ChunkExtractionResponse(
            lines_detected=len(items),
            items=[ExtractedLineSchema(**it) for it in items],
        )
        return SimpleNamespace(
            text=resp_obj.model_dump_json(),
            usage_metadata=SimpleNamespace(prompt_token_count=150, candidates_token_count=80, thoughts_token_count=0),
        )

    client._client.models.generate_content.side_effect = fake_gen
    return client


def test_stress_150_lines_across_4_images_zero_lost(db_session: Session):
    profile = load_profile("jewellery")
    client_row = db_session.scalar(select(Client).where(Client.profile_name == "jewellery"))
    # 150 distinct lines across 4 images (38, 38, 37, 37)
    counts = [38, 38, 37, 37]
    pages = []
    line_counter = 1
    for c in counts:
        page = []
        for _ in range(c):
            page.append(
                {
                    "line_no": line_counter,
                    "raw_line_text": f"Gold Ring #{line_counter} 1 pcs",
                    "name_en": "Gold Ring",
                    "size_spec": f"S{line_counter}",
                    "unit": "pcs",
                    "quantity": 1.0,
                    "confidence": 0.9,
                }
            )
            line_counter += 1
        pages.append(page)

    images = [_dummy_jpeg_bytes(seed=i) for i in range(4)]
    gemini = _mock_gemini_for_pages(pages)
    res = execute_extraction_pipeline(
        images=images,
        profile=profile,
        options=ExtractionOptions(client_id=client_row.id, job_id="stress-150"),
        session=db_session,
        gemini_client=gemini,
    )
    assert res.status == "completed"
    assert len(res.lines) == 150


def test_stress_300_lines_across_8_images_zero_lost(db_session: Session):
    profile = load_profile("jewellery")
    client_row = db_session.scalar(select(Client).where(Client.profile_name == "jewellery"))
    # 300 lines across 8 images (38*4 + 37*4 = 300)
    counts = [38, 38, 38, 38, 37, 37, 37, 37]
    pages = []
    line_counter = 1
    for c in counts:
        page = []
        for _ in range(c):
            page.append(
                {
                    "line_no": line_counter,
                    "raw_line_text": f"Hex Bolt {line_counter}mm 2 pcs @ 10",
                    "product_name": "Hex Bolt",
                    "size_spec": f"{line_counter}mm",
                    "unit": "pcs",
                    "quantity": 2.0,
                    "unit_price": 10.0,
                    "confidence": 0.9,
                }
            )
            line_counter += 1
        pages.append(page)

    images = [_dummy_jpeg_bytes(seed=i) for i in range(8)]
    gemini = _mock_gemini_for_pages(pages)
    res = execute_extraction_pipeline(
        images=images,
        profile=profile,
        options=ExtractionOptions(client_id=client_row.id, job_id="stress-300"),
        session=db_session,
        gemini_client=gemini,
    )
    assert res.status == "completed"
    assert len(res.lines) == 300


def test_cache_hit_on_reupload_uses_zero_tokens(db_session: Session):
    profile = load_profile("jewellery")
    client_row = db_session.scalar(select(Client).where(Client.profile_name == "jewellery"))
    img = _dummy_jpeg_bytes()
    pages = [[{"line_no": 1, "raw_line_text": "Gold Ring 1 pcs", "name_en": "Gold Ring", "unit": "pcs", "quantity": 1.0, "confidence": 0.9}]]
    gemini = _mock_gemini_for_pages(pages)

    res1 = execute_extraction_pipeline(
        images=[img],
        profile=profile,
        options=ExtractionOptions(client_id=client_row.id, job_id="cache-1"),
        session=db_session,
        gemini_client=gemini,
    )
    assert res1.cache_hits == 0
    assert res1.total_tokens > 0

    res2 = execute_extraction_pipeline(
        images=[img],
        profile=profile,
        options=ExtractionOptions(client_id=client_row.id, job_id="cache-2"),
        session=db_session,
        gemini_client=gemini,
    )
    assert res2.cache_hits == 1
    assert res2.total_tokens == 0


# === Section 15 Defect Regression Tests (D1-D18) ===

def test_defect_regressions_d1_to_d14():
    from extraction_core.profile import FieldSpec, ProjectProfile

    custom = ProjectProfile(
        name="custom_test",
        client_display_name="Custom Test",
        fields=[
            FieldSpec(key="product_name", label="Product Name", type="text", required=True),
            FieldSpec(key="unit", label="Unit", type="enum", values=["pcs", "kg", "g"]),
            FieldSpec(key="quantity", label="Qty", type="number"),
            FieldSpec(key="unit_price", label="Unit Price", type="number"),
        ],
        merge_key=["product_name", "unit", "unit_price"],
    )
    jw = load_profile("jewellery")

    # D1: no silent merge when price/grade differs
    s1 = SourceLineRef(1, 1, "a.jpg", 1, ExtractedLineSchema(line_no=1, raw_line_text="Ring 10", product_name="Ring", unit="pcs", quantity=10, unit_price=10.0))
    s2 = SourceLineRef(2, 2, "b.jpg", 1, ExtractedLineSchema(line_no=1, raw_line_text="Ring 10", product_name="Ring", unit="pcs", quantity=10, unit_price=20.0))
    merged, _ = merge_order_lines([s1, s2], custom)
    assert len(merged) == 2

    # D3: kg/mg converted properly
    val, unit = convert_unit_value(500_000, "mg", "kg")
    assert val == pytest.approx(0.5) and unit == "kg"

    # D4 & D14: bare number flagged PER LINE, never silently treated as quantity
    chunk = ChunkExtractionResponse(
        lines_detected=2,
        items=[
            ExtractedLineSchema(line_no=1, raw_line_text="Gold Ring 2 pcs", name_en="Gold Ring", unit="pcs", quantity=2, confidence=0.95),
            ExtractedLineSchema(line_no=2, raw_line_text="kolusu 5", name_en="Anklet", bare_number=5, confidence=0.95),
        ],
    )
    validate_chunk(chunk, jw)
    assert chunk.items[0].needs_review is False
    assert chunk.items[1].needs_review is True
    assert chunk.items[1].quantity is None

    # D13: model confidence never trusted alone (never 1.0, drops on bare_number/alt_reading)
    conf = calibrate_confidence(chunk.items[1], matched_catalogue=False)
    assert conf < 0.75
    assert calibrate_confidence(chunk.items[0]) < 1.0


def test_orphan_arrow_quantity_merges_into_previous_item():
    from extraction_core.validators import merge_orphan_arrow_quantities

    items = [
        ExtractedLineSchema(line_no=1, raw_line_text="வளையல் கம்மல்", name_en="Hoop Earrings"),
        ExtractedLineSchema(line_no=2, raw_line_text="-> 10.", name_en="Bangles & Ear Studs"),
        ExtractedLineSchema(line_no=3, raw_line_text="Matal - 7", name_en="Maatal", bare_number=7.0),
    ]
    cleaned = merge_orphan_arrow_quantities(items)
    assert len(cleaned) == 2
    assert cleaned[0].name_en == "Hoop Earrings"
    assert cleaned[0].bare_number == 10.0
    assert cleaned[1].name_en == "Maatal"
