"""HTTP client for Streamlit UI -> FastAPI backend communication (no business logic in UI)."""

from __future__ import annotations

import os
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()


class BackendUnavailableError(RuntimeError):
    """Raised when the FastAPI backend is unreachable."""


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


def export_print_html(job_id: str, language: str = "both", bw_mode: bool = False) -> str:
    resp = api_request("GET", f"/api/v1/jobs/{job_id}/export/print", params={"language": language, "bw_mode": str(bw_mode).lower()})
    resp.raise_for_status()
    return resp.text
