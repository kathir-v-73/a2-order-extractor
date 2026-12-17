"""HTTP client for Streamlit UI -> FastAPI backend communication (no business logic in UI)."""

from __future__ import annotations

import os
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()


class BackendUnavailableError(RuntimeError):
    """Raised when the FastAPI backend is unreachable."""


def format_api_error(exc: Exception) -> str:
    """Return a clear, user-friendly description for any API / HTTP / token error."""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        detail = ""
        try:
            detail = exc.response.json().get("detail", "")
        except Exception:
            detail = exc.response.text[:200]
        if code in (401, 403):
            return "Authentication failed or access token expired. Check API_KEY / GEMINI_API_KEY and try again."
        if code == 429:
            return "Too many requests or token quota exceeded. Please try again later."
        if code in (502, 503, 504):
            return "The service is temporarily busy or unavailable. Please try again later."
        if detail:
            return f"Request error ({code}): {detail}"
        return f"Server returned status {code}. Please try again later."
    return str(exc) or type(exc).__name__


def _base_url() -> str:
    return os.environ.get("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")


def _headers() -> dict[str, str]:
    key = os.environ.get("API_KEY", "")
    return {"X-API-Key": key} if key else {}


def api_request(method: str, path: str, **kwargs: Any) -> httpx.Response:
    """Make an HTTP request to FastAPI; raise BackendUnavailableError on connection failure."""
    url = f"{_base_url()}{path}"
    headers = {**_headers(), **kwargs.pop("headers", {})}
    try:
        with httpx.Client(timeout=30.0) as client:
            return client.request(method, url, headers=headers, **kwargs)
    except (httpx.ConnectError, httpx.TimeoutException) as exc:
        raise BackendUnavailableError(f"Backend unreachable at {_base_url()}: {exc}") from exc


def health_check() -> dict[str, Any]:
    resp = api_request("GET", "/health")
    resp.raise_for_status()
    return resp.json()


def get_profiles() -> list[dict[str, Any]]:
    resp = api_request("GET", "/api/v1/profiles")
    resp.raise_for_status()
    return resp.json().get("profiles", [])


def compress_file(filename: str, data: bytes, max_image_side: int = 2000, binarise: bool = False, deskew: bool = True) -> dict[str, Any]:
    resp = api_request(
        "POST",
        "/api/v1/compress",
        files={"file": (filename, data, "image/jpeg")},
        data={"max_image_side": str(max_image_side), "binarise": str(binarise).lower(), "deskew": str(deskew).lower()},
    )
    resp.raise_for_status()
    return resp.json()


def create_job(
    files: list[tuple[str, bytes]],
    profile_name: str,
    output_language: str,
    binarise: bool,
    deskew: bool,
    bare_number_meaning: str,
    customer_name: str = "",
) -> dict[str, Any]:
    multipart = [("files", (name, data, "image/jpeg")) for name, data in files]
    resp = api_request(
        "POST",
        "/api/v1/jobs",
        files=multipart,
        data={
            "profile_name": profile_name,
            "output_language": output_language,
            "binarise": str(binarise).lower(),
            "deskew": str(deskew).lower(),
            "bare_number_meaning": bare_number_meaning,
            "customer_name": customer_name,
        },
    )
    resp.raise_for_status()
    return resp.json()


def get_job(job_id: str) -> dict[str, Any] | None:
    resp = api_request("GET", f"/api/v1/jobs/{job_id}")
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()


def cancel_job(job_id: str) -> dict[str, Any]:
    resp = api_request("POST", f"/api/v1/jobs/{job_id}/cancel")
    resp.raise_for_status()
    return resp.json()


def discard_job(job_id: str) -> dict[str, Any]:
    resp = api_request("DELETE", f"/api/v1/jobs/{job_id}")
    resp.raise_for_status()
    return resp.json()


def get_job_items(job_id: str) -> dict[str, Any] | None:
    resp = api_request("GET", f"/api/v1/jobs/{job_id}/items")
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()


def update_job_items(job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    resp = api_request("PUT", f"/api/v1/jobs/{job_id}/items", json=payload)
    resp.raise_for_status()
    return resp.json()


def confirm_job(job_id: str) -> dict[str, Any]:
    resp = api_request("POST", f"/api/v1/jobs/{job_id}/confirm")
    resp.raise_for_status()
    return resp.json()


def list_orders(status: str | None = None) -> list[dict[str, Any]]:
    params = {"status": status} if status else {}
    resp = api_request("GET", "/api/v1/orders", params=params)
    resp.raise_for_status()
    return resp.json().get("orders", [])


def get_order_detail(order_id: int | str) -> dict[str, Any] | None:
    resp = api_request("GET", f"/api/v1/orders/{order_id}")
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()


def cancel_order(order_id: int | str) -> dict[str, Any]:
    resp = api_request("POST", f"/api/v1/orders/{order_id}/cancel")
    resp.raise_for_status()
    return resp.json()


def get_catalogue(profile_name: str = "jewellery") -> dict[str, Any]:
    resp = api_request("GET", "/api/v1/catalogue", params={"profile_name": profile_name})
    resp.raise_for_status()
    return resp.json()


def create_alias(catalogue_item_id: int, alias_text: str) -> dict[str, Any]:
    resp = api_request("POST", "/api/v1/catalogue/aliases", json={"catalogue_item_id": catalogue_item_id, "alias_text": alias_text})
    resp.raise_for_status()
    return resp.json()


def patch_alias(alias_id: int, verified: bool | None = None, alias_text: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if verified is not None:
        body["verified"] = verified
    if alias_text is not None:
        body["alias_text"] = alias_text
    resp = api_request("PATCH", f"/api/v1/catalogue/aliases/{alias_id}", json=body)
    resp.raise_for_status()
    return resp.json()


def delete_alias(alias_id: int) -> dict[str, Any]:
    resp = api_request("DELETE", f"/api/v1/catalogue/aliases/{alias_id}")
    resp.raise_for_status()
    return resp.json()


def get_usage() -> dict[str, Any]:
    resp = api_request("GET", "/api/v1/usage")
    resp.raise_for_status()
    return resp.json()


def export_excel(job_id: str, language: str = "both") -> bytes:
    resp = api_request("GET", f"/api/v1/jobs/{job_id}/export/excel", params={"language": language})
    resp.raise_for_status()
    return resp.content


def export_print_html(job_id: str, language: str = "both", bw_mode: bool = False, columns: list[str] | None = None) -> str:
    params: dict[str, Any] = {"language": language, "bw_mode": str(bw_mode).lower()}
    if columns:
        params["columns"] = ",".join(columns)
    resp = api_request("GET", f"/api/v1/jobs/{job_id}/export/print", params=params)
    resp.raise_for_status()
    return resp.text


def list_bills(job_id: str | None = None, party_name: str | None = None, doc_date: str | None = None) -> list[dict[str, Any]]:
    params: dict[str, Any] = {}
    if job_id:
        params["job_id"] = job_id
    if party_name:
        params["party_name"] = party_name
    if doc_date:
        params["doc_date"] = doc_date
    resp = api_request("GET", "/api/v1/bills", params=params)
    resp.raise_for_status()
    return resp.json()


def get_bill(doc_id: int | str) -> dict[str, Any]:
    resp = api_request("GET", f"/api/v1/bills/{doc_id}")
    resp.raise_for_status()
    return resp.json()


def update_bill(doc_id: int | str, payload: dict[str, Any]) -> dict[str, Any]:
    resp = api_request("PUT", f"/api/v1/bills/{doc_id}", json=payload)
    resp.raise_for_status()
    return resp.json()


def confirm_bill(doc_id: int | str) -> dict[str, Any]:
    resp = api_request("POST", f"/api/v1/bills/{doc_id}/confirm")
    resp.raise_for_status()
    return resp.json()


def export_bill(doc_id: int | str, fmt: str = "excel") -> bytes:
    resp = api_request("GET", f"/api/v1/bills/{doc_id}/export/{fmt}")
    resp.raise_for_status()
    return resp.content


def export_bill_print_html(
    doc_id: int | str,
    bw_mode: bool = False,
    columns: list[str] | None = None,
    include_header: bool = True,
    include_totals: bool = True,
    include_signatures: bool = True,
    include_footer: bool = True,
) -> str:
    params: dict[str, Any] = {
        "bw_mode": str(bw_mode).lower(),
        "include_header": str(include_header).lower(),
        "include_totals": str(include_totals).lower(),
        "include_signatures": str(include_signatures).lower(),
        "include_footer": str(include_footer).lower(),
    }
    if columns:
        params["columns"] = ",".join(columns)
    resp = api_request("GET", f"/api/v1/bills/{doc_id}/export/print", params=params)
    resp.raise_for_status()
    return resp.text


def merge_bills(doc_ids: list[int]) -> dict[str, Any]:
    resp = api_request("POST", "/api/v1/bills/merge", json={"doc_ids": doc_ids})
    resp.raise_for_status()
    return resp.json()


def export_all_bills_excel(job_id: str | None = None) -> bytes:
    params = {"job_id": job_id} if job_id else {}
    resp = api_request("GET", "/api/v1/bills/export/excel", params=params)
    resp.raise_for_status()
    return resp.content


def get_job_image_bytes(job_id: str, image_name: str) -> bytes:
    resp = api_request("GET", f"/api/v1/jobs/{job_id}/images/{image_name}")
    resp.raise_for_status()
    return resp.content
