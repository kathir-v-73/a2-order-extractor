"""Navigation, Back-button, redirect, and cancel-flow tests using streamlit.testing.v1.AppTest."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

import ui.api_client as api_client

APP_PATH = str(Path(__file__).resolve().parent.parent / "ui" / "streamlit_app.py")


@pytest.fixture()
def mock_api():
    sample_profiles = [
        {"name": "jewellery", "client_display_name": "SMJ Jewellery", "order_prefix": "SMJ", "default_output_language": "both", "currency": "INR", "merge_key": ["catalogue_item_id_or_name_en"]},
        {"name": "hardware", "client_display_name": "A2 Hardware Supply", "order_prefix": "A2", "default_output_language": "en", "currency": "INR", "merge_key": ["product_name"]},
    ]
    sample_job = {
        "job_id": "job-nav-1",
        "profile_name": "jewellery",
        "output_language": "both",
        "status": "review",
        "cancel_requested": False,
        "progress_percent": 100,
        "image_count": 1,
        "lines_count": 2,
        "total_tokens": 100,
        "total_cost": 0.0001,
        "cache_hits": 0,
        "repairs_made": 0,
        "error_message": None,
        "order_id": 1,
        "order_number": "SMJ-20261209-001",
        "images": [],
    }
    sample_items = {
        "job_id": "job-nav-1",
        "profile_name": "jewellery",
        "order": {
            "id": 1,
            "order_number": "SMJ-20261209-001",
            "status": "draft",
            "customer_name": "Test Customer",
            "language": "both",
            "bare_number_meaning": "ask",
            "notes": "",
        },
        "merged_items": [
            {
                "id": 10,
                "row_order": 1,
                "raw_line_text": "Gold Ring 2 pcs",
                "name_en": "Gold Ring",
                "name_ta": "தங்க மோதிரம்",
                "unit": "pcs",
                "quantity": 2.0,
                "unit_price": None,
                "individual_weight": None,
                "confidence": 0.9,
                "needs_review": False,
                "bare_number": None,
            }
        ],
        "per_image_items": [
            {"id": 1, "image_id": 1, "line_no": 1, "raw_line_text": "Gold Ring 2 pcs", "name_en": "Gold Ring", "name_ta": "தங்க மோதிரம்", "unit": "pcs", "quantity": 2.0, "confidence": 0.9, "needs_review": False}
        ],
    }
    sample_orders = [
        {"id": 1, "job_id": "job-nav-1", "order_number": "SMJ-20261209-001", "customer_name": "Test Customer", "order_date": "2026-12-09", "language": "both", "status": "confirmed", "overall_confidence": 0.9}
    ]
    sample_order_detail = {"order": sample_orders[0], "items": sample_items["merged_items"]}

    with (
        patch.object(api_client, "health_check", return_value={"status": "ok", "database": "connected"}),
        patch.object(api_client, "get_profiles", return_value=sample_profiles),
        patch.object(api_client, "get_job", return_value=sample_job),
        patch.object(api_client, "get_job_items", return_value=sample_items),
        patch.object(api_client, "update_job_items", return_value={"updated": True}),
        patch.object(api_client, "confirm_job", return_value={"order_id": 1, "order_number": "SMJ-20261209-001", "status": "confirmed"}),
        patch.object(api_client, "discard_job", return_value={"deleted": True}),
        patch.object(api_client, "cancel_job", return_value={"job_id": "job-nav-1", "status": "cancelled"}),
        patch.object(api_client, "list_orders", return_value=sample_orders),
        patch.object(api_client, "get_order_detail", return_value=sample_order_detail),
        patch.object(api_client, "cancel_order", return_value={"id": 1, "status": "cancelled"}),
        patch.object(api_client, "get_catalogue", return_value={"items": [{"id": 1, "english_name": "Anklet", "tamil_name": "கொலுசு", "tanglish_name": "kolusu", "category": "Anklet", "verified": True, "source": "seed"}], "aliases": [{"id": 1, "catalogue_item_id": 1, "alias_text": "pavadai chain", "kind": "tanglish", "verified": False}]}),
        patch.object(api_client, "get_usage", return_value={"today_tokens": 100, "today_cost": 0.001, "month_tokens": 500, "month_cost": 0.005, "cache_hit_rate": 0.5, "by_model": {}, "top_jobs": [], "recent_logs": []}),
        patch.object(api_client, "export_excel", return_value=b"PK\x03\x04"),
        patch.object(api_client, "export_print_html", return_value="<html><body>Print</body></html>"),
    ):
        yield


def test_upload_page_renders_and_back_to_orders(mock_api):
    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.run()
    assert not at.exception
    assert at.title[0].value == "Upload & Extract"
    at.button(key="back_btn_Upload & Extract").click().run()
    assert not at.exception
    assert at.title[0].value == "Orders"


def test_review_without_job_redirects_to_upload(mock_api):
    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.run()
    at.switch_page("pages/review.py").run()
    assert not at.exception
    assert at.title[0].value == "Upload & Extract"


def test_review_with_invalid_job_redirects_to_upload(mock_api):
    with patch.object(api_client, "get_job", return_value=None):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        at.query_params["job"] = "does-not-exist"
        at.switch_page("pages/review.py").run()
        assert not at.exception
        assert at.title[0].value == "Upload & Extract"


def test_review_save_confirm_and_back(mock_api):
    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.run()
    at.query_params["job"] = "job-nav-1"
    at.switch_page("pages/review.py").run()
    assert not at.exception
    assert at.title[0].value == "Review & Edit"

    at.button(key="save_draft_btn").click().run()
    assert not at.exception
    assert at.title[0].value == "Review & Edit"

    at.button(key="confirm_order_btn").click().run()
    assert not at.exception
    assert at.title[0].value == "Order Detail"

    at.button(key="back_btn_Order Detail").click().run()
    assert not at.exception
    assert at.title[0].value == "Orders"


def test_all_remaining_pages_and_back_buttons(mock_api):
    cases = [
        ("pages/orders.py", "Orders", "back_btn_Orders", "Upload & Extract"),
        ("pages/catalogue.py", "Catalogue", "back_btn_Catalogue", "Orders"),
        ("pages/compressor.py", "Compressor Tool", "back_btn_Compressor Tool", "Upload & Extract"),
        ("pages/usage.py", "Token Usage", "back_btn_Token Usage", "Orders"),
        ("pages/settings.py", "Settings", "back_btn_Settings", "Upload & Extract"),
    ]
    for page_path, expected_title, back_key, expected_back_title in cases:
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        at.switch_page(page_path).run()
        assert not at.exception
        assert at.title[0].value == expected_title
        at.button(key=back_key).click().run()
        assert not at.exception
        assert at.title[0].value == expected_back_title


def test_order_detail_invalid_id_redirects_to_orders(mock_api):
    with patch.object(api_client, "get_order_detail", return_value=None):
        at = AppTest.from_file(APP_PATH, default_timeout=15)
        at.run()
        at.query_params["order"] = "999999"
        at.switch_page("pages/order_detail.py").run()
        assert not at.exception
        assert at.title[0].value == "Orders"
