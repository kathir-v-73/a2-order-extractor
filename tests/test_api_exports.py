"""Tests for Phase 6 (FastAPI endpoints, auth, cancel, discard) and Phase 8 (Excel + Print exports)."""

from __future__ import annotations

import io
import os
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.app.config import get_settings
from backend.app.db import reset_engine_cache
from backend.app.main import app


def _jpeg_bytes() -> bytes:
    img = Image.new("RGB", (300, 300), color=(248, 246, 240))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture()
def api_client(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "api_test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("API_KEY", "test-secret-key")
    monkeypatch.setenv("UPLOADS_DIR", str(tmp_path / "uploads"))
    get_settings.cache_clear()
    reset_engine_cache()

    with TestClient(app) as client:
        yield client

    get_settings.cache_clear()
    reset_engine_cache()


def test_health_and_auth_required(api_client: TestClient):
    h = api_client.get("/health")
    assert h.status_code == 200
    assert h.json()["database"] == "connected"

    # D18: missing X-API-Key must be rejected
    unauth = api_client.get("/api/v1/profiles")
    assert unauth.status_code == 401

    ok = api_client.get("/api/v1/profiles", headers={"X-API-Key": "test-secret-key"})
    assert ok.status_code == 200
    names = [p["name"] for p in ok.json()["profiles"]]
    assert "jewellery" in names and "smj_bills" in names


def test_compress_and_catalogue_endpoints(api_client: TestClient):
    headers = {"X-API-Key": "test-secret-key"}
    res = api_client.post(
        "/api/v1/compress",
        headers=headers,
        files={"file": ("slip.jpg", _jpeg_bytes(), "image/jpeg")},
    )
    assert res.status_code == 200
    assert res.json()["before_bytes"] > 0

    cat = api_client.get("/api/v1/catalogue?profile_name=jewellery", headers=headers)
    assert cat.status_code == 200
    assert len(cat.json()["items"]) == 112


def test_job_upload_invalid_rejected_before_disk_write(api_client: TestClient):
    headers = {"X-API-Key": "test-secret-key"}
    bad = api_client.post(
        "/api/v1/jobs",
        headers=headers,
        data={"profile_name": "jewellery"},
        files={"files": ("bad.jpg", b"not-an-image", "image/jpeg")},
    )
    assert bad.status_code == 400


def test_excel_and_print_export_services(tmp_path: Path):
    from datetime import datetime, timezone
    from backend.app.models import ExtractedLine, Job, JobImage, Order, OrderItem
    from backend.app.services.export_excel import generate_order_excel
    from backend.app.services.export_print import generate_order_print_html
    from extraction_core.profile import load_profile

    profile = load_profile("jewellery")
    job = Job(
        id="j-exp",
        client_id=1,
        profile_name="jewellery",
        profile_hash=profile.profile_hash,
        prompt_version="v1",
        output_language="both",
        status="confirmed",
        total_tokens=500,
        total_cost=0.001,
    )
    order = Order(
        id=1,
        job_id="j-exp",
        order_number="SMJ-20261209-001",
        customer_name="Lakshmi Stores",
        order_date=datetime(2026, 12, 9, tzinfo=timezone.utc),
        language="both",
        status="confirmed",
        overall_confidence=0.92,
    )
    img = JobImage(id=1, job_id="j-exp", original_name="slip1.jpg", image_hash="abc", stored_path="uploads/slip1.jpg")
    el = ExtractedLine(
        id=1,
        job_id="j-exp",
        image_id=1,
        line_no=1,
        raw_line_text="kolusu 2 pair 15g",
        name_en="Anklet",
        name_ta="கொலுசு",
        name_tanglish="kolusu",
        unit="pair",
        quantity=2.0,
        individual_weight=15.0,
        confidence=0.92,
    )
    oi = OrderItem(
        id=1,
        order_id=1,
        row_order=1,
        raw_line_text="kolusu 2 pair 15g",
        name_en="Anklet",
        name_ta="கொலுசு",
        name_tanglish="kolusu",
        category="Anklet",
        qualifier="Silver",
        purity="925",
        unit="pair",
        quantity=2.0,
        individual_weight=15.0,
        total_weight=30.0,
        confidence=0.92,
        needs_review=True,
    )

    xlsx = generate_order_excel(
        order=order,
        items=[oi],
        job=job,
        extracted_lines=[el],
        images_by_id={1: img},
        profile=profile,
    )
    wb = openpyxl.load_workbook(io.BytesIO(xlsx), data_only=False)
    assert wb.sheetnames == ["Order", "Per-Image Detail", "Summary"]
    ws = wb["Order"]
    assert ws.column_dimensions["A"].width >= 18
    assert "SMJ-20261209-001" == ws["B3"].value
    # Tamil text round-trip
    assert ws["C7"].value == "கொலுசு"
    # Live formula for total_weight
    assert str(ws["K7"].value).startswith("=IF(")
    assert str(ws["I8"].value).startswith("=SUM(")

    html_out = generate_order_print_html(order=order, items=[oi], profile=profile)
    assert "@page" in html_out
    assert "window.print()" in html_out
    assert "கொலுசு" in html_out
    assert "Authorised Signatory" in html_out
