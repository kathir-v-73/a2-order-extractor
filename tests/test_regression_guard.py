"""Regression guard tests ensuring Handwritten Order mode stays byte-identical and unbroken."""

from __future__ import annotations

import hashlib
import io
from datetime import datetime, timezone

import openpyxl

from backend.app.models import ExtractedLine, Job, JobImage, Order, OrderItem
from backend.app.services.export_excel import generate_order_excel
from extraction_core.profile import load_profile
from extraction_core.prompts import build_extraction_prompt

# Captured baseline SHA-256 of build_extraction_prompt(jewellery, glossary=["Gold Ring | தங்க மோதிரம் | thanga mothiram"], "both")
EXPECTED_JEWELLERY_PROMPT_SHA256 = "2b2cb62a2fba732ed155decde13b655089aa8dd93194a7dfa367cff2bc452bda"


def test_order_prompt_snapshot_unchanged():
    profile = load_profile("jewellery")
    glossary = ["Gold Ring | தங்க மோதிரம் | thanga mothiram"]
    prompt = build_extraction_prompt(profile, glossary_lines=glossary, output_language="both")
    digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    assert digest == EXPECTED_JEWELLERY_PROMPT_SHA256
    assert getattr(profile, "mode", "order") == "order"


def test_existing_order_excel_export_unchanged():
    profile = load_profile("jewellery")
    job = Job(
        id="reg-1",
        client_id=1,
        profile_name="jewellery",
        profile_hash=profile.profile_hash,
        prompt_version="v1",
        output_language="both",
        status="confirmed",
    )
    order = Order(
        id=1,
        job_id="reg-1",
        order_number="SMJ-20261215-001",
        customer_name="Regression Check",
        order_date=datetime(2026, 12, 15, tzinfo=timezone.utc),
        language="both",
        status="confirmed",
        overall_confidence=0.95,
    )
    img = JobImage(id=1, job_id="reg-1", original_name="s.jpg", image_hash="h", stored_path="uploads/s.jpg")
    el = ExtractedLine(id=1, job_id="reg-1", image_id=1, line_no=1, raw_line_text="kolusu 2 pair", name_en="Anklet", name_ta="கொலுசு", unit="pair", quantity=2.0, confidence=0.95)
    oi = OrderItem(id=1, order_id=1, row_order=1, raw_line_text="kolusu 2 pair", name_en="Anklet", name_ta="கொலுசு", name_tanglish="kolusu", category="Anklet", unit="pair", quantity=2.0, confidence=0.95)
    xlsx = generate_order_excel(order=order, items=[oi], job=job, extracted_lines=[el], images_by_id={1: img}, profile=profile)
    wb = openpyxl.load_workbook(io.BytesIO(xlsx), data_only=False)
    assert wb.sheetnames == ["Order", "Per-Image Detail", "Summary"]
    assert wb["Order"]["C7"].value == "கொலுசு"
