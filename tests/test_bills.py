"""Tests for SMJ Supplier Bills (document mode): parsers, validators, pipeline, exports, and API."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

import openpyxl
from PIL import Image
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.services.export_bills import (
    generate_bills_csv,
    generate_bills_excel,
    generate_bills_json,
    generate_bills_print_html,
)
from extraction_core.pipeline_bills import execute_bills_pipeline
from extraction_core.profile import load_profile
from extraction_core.schemas import ExtractionOptions
from extraction_core.schemas_bills import (
    BillDocumentResult,
    BillHeader,
    BillLine,
    BillPageResponse,
    BillTotals,
    VisionBillHeader,
    VisionBillLine,
    VisionBillTotals,
)
from extraction_core.validators_bills import (
    normalise_bhav_per_gram,
    parse_slash_decimal,
    reconcile_bill_document,
    validate_bill_row,
)


def _make_dummy_jpeg(color: tuple[int, int, int] = (255, 255, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (200, 120), color=color).save(buf, format="JPEG")
    return buf.getvalue()


def test_slash_decimal_and_bhav_normalisation():
    assert parse_slash_decimal("95/675") == 95.675
    assert parse_slash_decimal("1344/480") == 1344.480
    assert parse_slash_decimal("1,318.50") == 1318.50
    assert parse_slash_decimal("G.R. 9/12 stone") is None

    assert normalise_bhav_per_gram(93900.0, "per_kg") == 93.9
    assert normalise_bhav_per_gram(131.60, "per_g") == 131.60


def test_validate_bill_row_rajesh_and_flag_only():
    # Valid Rajesh row: 85.5 * (64 + 12.5)% = 65.4075 (~65.4), labour 11.50 * 85.5 = 983.25 (~983)
    ok_row = BillLine(
        line_no=1,
        item_name="FANCY CHAIN",
        gross_wt=100.0,
        less_wt=14.5,
        net_wt=85.5,
        touch_pct=64.0,
        wastage_pct=12.5,
        effective_touch_pct=76.5,
        fine_wt=65.4,
        labour_rate=11.5,
        labour_basis="per_g",
        labour_amount=983.0,
        raw_row_text="FANCY CHAIN 100.0 14.5 85.5 64.0 12.5 76.5 65.4 11.50 GM 983",
    )
    res_ok = validate_bill_row(ok_row, silver_rate_per_g=93.9)
    assert "GROSS_LESS_NET_MISMATCH" not in res_ok.flags
    assert "NET_TOUCH_FINE_MISMATCH" not in res_ok.flags
    assert res_ok.fine_value_rs == round(65.4 * 93.9, 2)
    assert res_ok.corrected is None

    # Printed paper discrepancy (e.g. Rajesh 776.0 - 0 != 562.6): flag ONLY, never overwrite
    bad_row = BillLine(
        line_no=2,
        item_name="FANCY CHAIN",
        gross_wt=776.0,
        less_wt=0.0,
        net_wt=562.6,
        raw_row_text="FANCY CHAIN 776.0 0.0 562.6",
    )
    res_bad = validate_bill_row(bad_row)
    assert "GROSS_LESS_NET_MISMATCH" in res_bad.flags
    assert res_bad.needs_review is True
    assert res_bad.net_wt == 562.6  # never overwritten!


def test_reconcile_bill_document_ok_and_shree_mixed_qty():
    # Shree-style mixed Qty: row 1 is pcs, row 2 is g; totals match
    doc = BillDocumentResult(
        header=BillHeader(doc_id="C1", supplier_name="Shree", doc_type="on_approval", silver_rate=132.0, silver_rate_unit="per_g"),
        lines=[
            BillLine(line_no=1, item_name="SILVER RING", pcs=10, unit="pcs", metal_rate=150.0, amount=1500.0, raw_row_text="1 SILVER RING 10 150 1500"),
            BillLine(line_no=2, item_name="ANKLET", net_wt=128.08, unit="g", metal_rate=132.0, amount=16906.56, raw_row_text="2 ANKLET 128.080 132 16906.56"),
        ],
        totals=BillTotals(item_count=2, total_pcs=10, total_net_wt=128.08, total_amount=18406.56),
    )
    rec = reconcile_bill_document(doc)
    assert rec.header.reconciliation_status == "ok"
    assert rec.totals.total_amount_delta == 0.0
    assert rec.totals.total_net_wt_delta == 0.0


def test_reconcile_bill_document_fail_on_printed_total_mismatch():
    doc = BillDocumentResult(
        header=BillHeader(doc_id="BAD1", supplier_name="Test"),
        lines=[
            BillLine(line_no=1, item_name="CHAIN", net_wt=100.0, amount=10000.0, raw_row_text="CHAIN 100 10000"),
        ],
        totals=BillTotals(total_net_wt=150.0, total_amount=15000.0),
    )
    rec = reconcile_bill_document(doc)
    assert rec.header.reconciliation_status == "fail"


def test_pipeline_bills_dedupes_rephotographed_page_and_never_merges_same_names():
    profile = load_profile("smj_bills")

    class FakeGemini:
        def generate_structured(self, **_kwargs):
            # Two photos of the exact same page (supplier=Rajesh, doc_no=R-1, page=1)
            # AND two distinct rows with identical name "RSL FANCY CHAIN"
            resp = BillPageResponse(
                header=VisionBillHeader(
                    supplier_name="Rajesh Silver Pvt Ltd",
                    doc_type="bill",
                    doc_no="R-1",
                    doc_date="2025-05-23",
                    party_name="MAHAMMAD JAVED",
                    silver_rate=93900.0,
                    silver_rate_unit="per_kg",
                ),
                rows=[
                    VisionBillLine(line_no=1, item_name="RSL FANCY CHAIN", net_wt=50.0, fine_wt=38.25, effective_touch_pct=76.5, raw_row_text="RSL FANCY CHAIN 50.0 38.25"),
                    VisionBillLine(line_no=2, item_name="RSL FANCY CHAIN", net_wt=75.0, fine_wt=57.375, effective_touch_pct=76.5, raw_row_text="RSL FANCY CHAIN 75.0 57.375"),
                ],
                totals=VisionBillTotals(item_count=2, total_net_wt=125.0, total_fine_wt=95.625),
                rows_detected=2,
                page_no=1,
                page_count=1,
            )
            return resp, {
                "prompt_tokens": 10,
                "output_tokens": 20,
                "thinking_tokens": 0,
                "cost": 0.0001,
                "raw_json": resp.model_dump_json(),
            }

    img1 = _make_dummy_jpeg((250, 250, 250))
    img2 = _make_dummy_jpeg((240, 240, 240))
    docs, _stats = execute_bills_pipeline(
        images=[img1, img2],
        profile=profile,
        options=ExtractionOptions(job_id="job-bill-test"),
        image_names=["p1_clean.jpg", "p1_angled.jpg"],
        gemini_client=FakeGemini(),
    )
    assert len(docs) == 1
    doc = docs[0]
    assert len(doc.source_images) == 1
    assert len(doc.duplicate_images_skipped) == 1
    # Identical item names MUST NOT be merged
    assert len(doc.lines) == 2
    assert doc.lines[0].net_wt == 50.0
    assert doc.lines[1].net_wt == 75.0
    assert doc.header.reconciliation_status == "ok"


def test_export_bills_5_sheets_and_formats():
    doc = BillDocumentResult(
        header=BillHeader(doc_id="DOC-1", supplier_name="Kovai Silver (P) Ltd", doc_no="15", silver_rate=131.6, silver_rate_unit="per_g", reconciliation_status="ok"),
        lines=[
            BillLine(line_no=1, page_no=1, item_name="92.5 - STUDS", pcs=60, unit="g", net_wt=56.4, touch_pct=100.0, fine_wt=56.4, labour_amount=3600.0, fine_value_rs=7422.24, raw_row_text="1 S 92.5 - STUDS 60 Gm 56.400 100.000 56.400 3600"),
        ],
        totals=BillTotals(item_count=1, total_net_wt=56.4, total_net_wt_computed=56.4, total_net_wt_delta=0.0, total_fine_wt=56.4, total_fine_wt_computed=56.4, total_fine_wt_delta=0.0, total_labour=3600.0, total_labour_computed=3600.0, total_labour_delta=0.0),
        source_images=["kovai.jpg"],
    )
    xlsx = generate_bills_excel([doc])
    wb = openpyxl.load_workbook(io.BytesIO(xlsx), data_only=False)
    assert wb.sheetnames == ["Documents", "Lines", "Totals_Reconciliation", "Needs_Review", "Source_Images"]
    ws_lines = wb["Lines"]
    headers = [ws_lines.cell(row=1, column=c).value for c in range(1, ws_lines.max_column + 1)]
    assert "Net Wt (g)" in headers
    assert "Labour (INR)" in headers
    assert "Bag Wt" not in headers  # empty columns omitted cleanly
    net_col = headers.index("Net Wt (g)") + 1
    lab_col = headers.index("Labour (INR)") + 1
    assert ws_lines.cell(row=2, column=net_col).number_format == "0.###"
    assert ws_lines.cell(row=2, column=lab_col).number_format == "#,##0.##"
    assert str(ws_lines.cell(row=3, column=net_col).value).startswith("=SUM(")

    print_html = generate_bills_print_html(doc)
    assert "#1B1934" in print_html
    assert "#FF5F2E" in print_html
    assert "window.print()" in print_html
    assert "Print A4" not in print_html
    assert "56.400" not in print_html  # no forced trailing zeros
    assert "56.4" in print_html
    assert "92.5 - STUDS" in print_html
    assert "Bag Wt" not in print_html
    assert "Corrected" not in print_html  # empty Corrected omitted in print

    csv_bytes = generate_bills_csv([doc])
    assert b"92.5 - STUDS" in csv_bytes
    json_bytes = generate_bills_json([doc])
    parsed = json.loads(json_bytes.decode("utf-8"))
    assert parsed[0]["header"]["supplier_name"] == "Kovai Silver (P) Ltd"


def test_bills_api_routes_list_and_404(tmp_path, monkeypatch):
    import backend.app.config as cfg_mod
    import backend.app.db as db_mod
    from backend.app.models import BillDocument, BillLineRow, BillTotalRow, Job

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'bills_test.db'}")
    monkeypatch.setenv("API_KEY", "")
    cfg_mod.get_settings.cache_clear()
    db_mod._engine = None
    db_mod._SessionLocal = None
    try:
        with TestClient(app) as client:
            r = client.get("/api/v1/bills")
            assert r.status_code == 200
            assert isinstance(r.json(), list)

            r404 = client.get("/api/v1/bills/nonexistent-bill-999")
            assert r404.status_code == 404

            # Seed one bill document and test GET, PUT (Save Edits), confirm, and export
            with db_mod.session_scope() as s:
                from sqlalchemy import select
                from backend.app.models import Client
                cl = s.scalar(select(Client))
                j = Job(id="job-api-bill-1", client_id=cl.id if cl else 1, profile_name="smj_bills", profile_hash="abc123", prompt_version="bills_v1", status="review")
                s.add(j)
                s.flush()
                bd = BillDocument(doc_uid="DOC-API-1", job_id=j.id, supplier_name="Kovai", silver_rate=131.6, silver_rate_unit="per_g")
                s.add(bd)
                s.flush()
                bl = BillLineRow(document_id=bd.id, line_no=1, page_no=1, item_name="STUDS", net_wt=56.4, touch_pct=100.0, fine_wt=56.4, raw_row_text="STUDS 56.4")
                s.add(bl)
                s.add(BillTotalRow(document_id=bd.id, totals_json='{"total_net_wt": 56.4}'))
                s.flush()
                doc_id = bd.id
                line_id = bl.id

            r_get = client.get(f"/api/v1/bills/{doc_id}")
            assert r_get.status_code == 200
            assert r_get.json()["doc_uid"] == "DOC-API-1"

            r_put = client.put(
                f"/api/v1/bills/{doc_id}",
                json={"party_name": "SMJ SALEM", "lines": [{"id": line_id, "corrected": "ok-checked", "net_wt": 56.4}]},
            )
            assert r_put.status_code == 200
            assert r_put.json()["header"]["party_name"] == "SMJ SALEM"
            assert r_put.json()["lines"][0]["corrected"] == "ok-checked"

            r_conf = client.post(f"/api/v1/bills/{doc_id}/confirm")
            assert r_conf.status_code == 200
            assert r_conf.json()["status"] == "confirmed"

            r_xlsx = client.get(f"/api/v1/bills/{doc_id}/export/excel")
            assert r_xlsx.status_code == 200
            assert len(r_xlsx.content) > 100

            r_print = client.get(f"/api/v1/bills/{doc_id}/export/print")
            assert r_print.status_code == 200
            assert "window.print()" in r_print.text

            # Seed 2 separate fragment bills and merge them via POST /api/v1/bills/merge
            with db_mod.session_scope() as s:
                bd1 = BillDocument(doc_uid="DOC-FRAG-1", job_id="job-api-bill-1", supplier_name="Rajesh Silver Pvt Ltd", doc_no="R-99", source_images_json='["p1.jpg"]')
                bd2 = BillDocument(doc_uid="DOC-FRAG-2", job_id="job-api-bill-1", source_images_json='["p2.jpg"]')
                s.add_all([bd1, bd2])
                s.flush()
                s.add(BillLineRow(document_id=bd1.id, line_no=1, page_no=1, item_name="CHAIN A", net_wt=50.0, fine_wt=38.25, raw_row_text="CHAIN A 50"))
                s.add(BillLineRow(document_id=bd2.id, line_no=1, page_no=2, item_name="CHAIN B", net_wt=50.0, fine_wt=38.25, raw_row_text="CHAIN B 50"))
                s.add(BillTotalRow(document_id=bd1.id, totals_json="{}"))
                s.add(BillTotalRow(document_id=bd2.id, totals_json='{"item_count": 2, "total_net_wt": 100.0, "total_fine_wt": 76.5}'))
                s.flush()
                id1, id2 = bd1.id, bd2.id

            r_merge = client.post("/api/v1/bills/merge", json={"doc_ids": [id1, id2]})
            assert r_merge.status_code == 200
            merged = r_merge.json()
            assert len(merged["lines"]) == 2
            assert merged["lines"][0]["line_no"] == 1
            assert merged["lines"][1]["line_no"] == 2
            assert merged["source_images"] == ["p1.jpg", "p2.jpg"]
            assert merged["header"]["reconciliation_status"] == "ok"

            r_all_xlsx = client.get("/api/v1/bills/export/excel")
            assert r_all_xlsx.status_code == 200
            assert len(r_all_xlsx.content) > 100
    finally:
        cfg_mod.get_settings.cache_clear()
        db_mod._engine = None
        db_mod._SessionLocal = None


def test_friendly_token_and_error_messages():
    from extraction_core.gemini_client import format_friendly_extraction_error

    msg_exp = format_friendly_extraction_error("401 API_KEY_INVALID: API key expired")
    assert "expired" in msg_exp.lower() and "try again later" in msg_exp.lower()

    msg_quota = format_friendly_extraction_error("429 RESOURCE_EXHAUSTED: quota exceeded")
    assert "quota" in msg_quota.lower() and "try again later" in msg_quota.lower()

    msg_busy = format_friendly_extraction_error("503 UNAVAILABLE")
    assert "try again later" in msg_busy.lower()
