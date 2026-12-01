"""Client for the ingestor API: the dashboard reads everything through it, never the database."""

from __future__ import annotations

import http.client
import json
import os
import urllib.error
import urllib.request
import uuid

import streamlit as st

API_URL = os.getenv("API_URL", "http://127.0.0.1:8080").rstrip("/")

VERDICTS = {
    "substantiated": {"label": "Substantiated", "color": "green", "hex": "#0aac23", "icon": ":material/check_circle:"},
    "vague": {"label": "Vague", "color": "orange", "hex": "#fbb315", "icon": ":material/help:"},
    "unsupported": {"label": "Unsupported", "color": "red", "hex": "#dc3c3d", "icon": ":material/cancel:"},
}


class ApiError(RuntimeError):
    pass


def _send(req: urllib.request.Request | str, timeout: float = 30):
    """Returns (status, JSON body). The API's error responses carry a ProblemDetail 'detail'."""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, json.loads(body) if body else None
    except urllib.error.HTTPError as exc:
        try:
            detail = json.load(exc).get("detail") or exc.reason
        except (ValueError, AttributeError):
            detail = exc.reason
        raise ApiError(f"The API rejected the request ({exc.code}): {detail}") from exc
    except (urllib.error.URLError, http.client.HTTPException, ConnectionError, TimeoutError) as exc:
        raise ApiError(f"Could not reach the API at {API_URL}: {exc}") from exc


def _get(path: str):
    return _send(f"{API_URL}{path}")[1]


def _multipart(fields: dict[str, str], file_field: str, filename: str, data: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
             for k, v in fields.items()]
    safe_name = filename.replace('"', "").replace("\r", "").replace("\n", "")
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; '
                 f'filename="{safe_name}"\r\nContent-Type: application/pdf\r\n\r\n'.encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def upload(filename: str, data: bytes, company: str, fiscal_year: int) -> tuple[dict, bool]:
    """Send a PDF into the pipeline. Returns (report, created); created is False when the
    same file was uploaded before, in which case the existing report comes back."""
    body, content_type = _multipart({"company": company, "fiscalYear": str(fiscal_year)}, "file", filename, data)
    req = urllib.request.Request(f"{API_URL}/api/reports", data=body, method="POST",
                                 headers={"Content-Type": content_type})
    status, report = _send(req, timeout=120)
    return report, status == 202


def delete_report(report_id: int) -> None:
    """Remove a report with its claims, verdicts and PDF. Refused (409) while a worker is on it."""
    _send(urllib.request.Request(f"{API_URL}/api/reports/{report_id}", method="DELETE"))
    clear_cache()


def reprocess(report_id: int) -> dict:
    """Send a report through the pipeline again."""
    report = _send(urllib.request.Request(f"{API_URL}/api/reports/{report_id}/reprocess", method="POST"))[1]
    clear_cache()
    return report


def clear_cache() -> None:
    """Drop cached API reads after a change, so every page shows the new state."""
    risk.clear()
    report_claims.clear()


def report(report_id: int) -> dict:
    """One report with its pipeline status (not cached: used to watch progress)."""
    return _get(f"/api/reports/{report_id}")


def reports() -> list[dict]:
    """Every uploaded report, whatever its status (not cached)."""
    return _get("/api/reports")


@st.cache_data(ttl=60, show_spinner=False)
def risk() -> list[dict]:
    """Every analysed report with its verdict counts and risk score, riskiest first."""
    return _get("/api/reports/risk")


@st.cache_data(ttl=60, show_spinner=False, max_entries=20)
def report_claims(report_id: int) -> dict:
    """One report's claims, each with its verdict and ranked evidence."""
    return _get(f"/api/reports/{report_id}/claims")


def report_name(r: dict) -> str:
    return f"{r['company']} FY{r['fiscalYear']}"


def where(location: dict) -> str:
    part = f"Principle {location['principle']}" if location.get("principle") else f"Section {location.get('section') or '-'}"
    return f"{location['kind']}, {part}, p. {location['page']}"

# BRSR topics a claim can be tagged with (mirrors nlp-analyzer/esg/claims/topics.py).
# brsr_core: the SEBI BRSR Core attribute, for topics that companies must have assured.
TOPICS = {
    "ghg": {"label": "GHG emissions", "brsr_core": "GHG footprint"},
    "water": {"label": "Water", "brsr_core": "Water footprint"},
    "energy": {"label": "Energy", "brsr_core": "Energy footprint"},
    "waste": {"label": "Waste and circularity", "brsr_core": "Embracing circularity"},
    "biodiversity": {"label": "Biodiversity and land", "brsr_core": None},
    "air": {"label": "Air pollution", "brsr_core": None},
    "sourcing": {"label": "Sustainable sourcing", "brsr_core": None},
}
