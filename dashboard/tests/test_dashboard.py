"""Dashboard tests against a small fake of the ingestor API, served over real HTTP.

A stand-in server (rather than mocking the client functions) exercises the real request code:
multipart encoding, headers, empty 204 bodies and the API's ProblemDetail errors. The pages are
run headlessly with Streamlit's AppTest.
"""

from __future__ import annotations

import datetime
import email
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import api

APP = Path(__file__).resolve().parents[1]


def risk_row(rid, company, sub, vague, unsup, score):
    return {"reportId": rid, "company": company, "fiscalYear": 2024, "claims": sub + vague + unsup,
            "substantiated": sub, "vague": vague, "unsupported": unsup, "riskScore": score}


def claim(cid, sentence, label, principle, topics=()):
    return {
        "id": cid, "sentence": sentence,
        "location": {"kind": "text", "section": "C", "principle": principle, "page": 30 + cid},
        "claimScore": 0.9, "specificityScore": 0.5, "prominence": 1.0, "topics": list(topics),
        "verdict": {"label": label, "confidence": 0.8, "reason": f"Reason for {cid}.", "citedChunkIds": []},
        "evidence": [{"chunkId": 100 + cid, "rank": 1, "text": "Passage text.", "retrievalScore": 0.03,
                      "rerankScore": 5.0, "cited": label == "substantiated", "ownPassage": False,
                      "location": {"kind": "table", "section": "C", "principle": principle, "page": 40}}],
    }


class FakeApi:
    """In-memory reports; records what the client sent."""

    def __init__(self):
        self.reports = {
            1: {"id": 1, "company": "NTPC", "fiscalYear": 2024, "originalFilename": "ntpc.pdf", "pageCount": 40,
                "status": "ANALYZED", "error": None, "createdAt": "2026-11-20T10:00:00Z", "updatedAt": None},
            2: {"id": 2, "company": "Wipro", "fiscalYear": 2024, "originalFilename": "wipro.pdf", "pageCount": 47,
                "status": "ANALYZING", "error": None, "createdAt": "2026-11-21T10:00:00Z", "updatedAt": None},
        }
        self.risk = [risk_row(1, "NTPC", 1, 1, 1, 64.0)]
        self.claims = {1: [claim(1, "We cut water use by 14%.", "substantiated", 6, ["water"]),
                           claim(2, "We care about the planet.", "vague", 6),
                           claim(3, "Emissions fell 30% by 2024.", "unsupported", 2, ["ghg"])]}
        self.received: dict = {}


def handler_for(fake: FakeApi):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, body=None):
            data = b"" if body is None else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/api/reports":
                return self.reply(200, sorted(fake.reports.values(), key=lambda r: -r["id"]))
            if self.path == "/api/reports/risk":
                return self.reply(200, fake.risk)
            if m := re.fullmatch(r"/api/reports/(\d+)/claims", self.path):
                rid = int(m[1])
                risk = next(r for r in fake.risk if r["reportId"] == rid)
                return self.reply(200, {"reportId": rid, "risk": risk, "claims": fake.claims[rid]})
            if m := re.fullmatch(r"/api/reports/(\d+)", self.path):
                report = fake.reports.get(int(m[1]))
                return self.reply(200, report) if report else self.reply(404, {"detail": "No report"})
            self.reply(404, {"detail": "Unknown path"})

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            msg = email.message_from_bytes(
                b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + body)
            parts = {p.get_param("name", header="content-disposition"): p for p in msg.get_payload()}
            fake.received = {"company": parts["company"].get_payload(), "fiscalYear": parts["fiscalYear"].get_payload(),
                             "filename": parts["file"].get_filename(), "data": parts["file"].get_payload(decode=True)}
            if int(fake.received["fiscalYear"]) < 2000:
                return self.reply(400, {"detail": "fiscalYear: must be at least 2000"})
            report = {**fake.reports[1], "id": 3, "company": fake.received["company"], "status": "UPLOADED"}
            fake.reports[3] = report
            self.reply(202, report)

        def do_DELETE(self):
            rid = int(self.path.rsplit("/", 1)[1])
            if rid not in fake.reports:
                return self.reply(404, {"detail": f"No report {rid}"})
            if fake.reports[rid]["status"] in ("PARSING", "ANALYZING"):
                return self.reply(409, {"detail": f"Report {rid} is being processed"})
            del fake.reports[rid]
            self.reply(204)

    return Handler


@pytest.fixture
def fake(monkeypatch):
    fake = FakeApi()
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(fake))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(api, "API_URL", f"http://127.0.0.1:{server.server_port}")
    api.clear_cache()
    yield fake
    server.shutdown()


def page(name: str) -> AppTest:
    at = AppTest.from_file(str(APP / "app_pages" / name), default_timeout=30)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


# --- API client ---------------------------------------------------------------------------

def test_upload_sends_the_pdf_and_fields_intact(fake):
    pdf = b"%PDF-1.7\r\n\x00\xff binary \r\n--looks-like-a-boundary\r\n%%EOF"
    report, created = api.upload('ntpc "fy24".pdf', pdf, "Infosys", 2025)
    assert created and report["id"] == 3
    assert fake.received == {"company": "Infosys", "fiscalYear": "2025", "filename": "ntpc fy24.pdf", "data": pdf}


def test_api_errors_carry_the_apis_message(fake):
    with pytest.raises(api.ApiError, match=r"\(400\).*must be at least 2000"):
        api.upload("a.pdf", b"%PDF-", "X", 1999)


def test_delete_succeeds_with_an_empty_body_and_is_refused_while_busy(fake):
    assert api.delete_report(1) is None
    assert 1 not in fake.reports
    with pytest.raises(api.ApiError, match=r"\(409\).*being processed"):
        api.delete_report(2)


def test_an_unreachable_api_is_a_readable_error(monkeypatch):
    monkeypatch.setattr(api, "API_URL", "http://127.0.0.1:9")  # nothing listens on the discard port
    with pytest.raises(api.ApiError, match="Could not reach the API"):
        api.reports()


# --- Pages --------------------------------------------------------------------------------

def test_overview_shows_metrics_and_filters_by_company(fake):
    at = page("overview.py")
    assert [m.value for m in at.metric][:2] == ["1", "3"]
    at.text_input(key="q").input("nothing like this").run()
    assert any("No report matches" in i.value for i in at.info)


def test_report_page_filters_claims(fake):
    at = page("report.py")
    assert any(c.value.startswith("3 of 3 claims") for c in at.caption)
    at.pills(key="verdict").set_value(["unsupported"]).run()
    assert any(c.value.startswith("1 of 3 claims") for c in at.caption)
    at.pills(key="verdict").set_value(list(api.VERDICTS)).run()
    at.selectbox(key="section").select("Principle 6").run()
    assert any(c.value.startswith("2 of 3 claims") for c in at.caption)


def test_report_page_refuses_an_unknown_report_link(fake):
    # Through the entrypoint: the not-found page links to other pages, which needs st.navigation.
    at = AppTest.from_file(str(APP / "streamlit_app.py"), default_timeout=30)
    at.switch_page("app_pages/report.py")
    at.query_params["report"] = "Removed Co FY2024"
    at.run()
    assert not at.exception
    assert any("no analysed report called" in w.value for w in at.warning)
    assert not any(getattr(b, "label", "") == "Manage" for b in at.get("menu_button"))


def test_upload_page_lists_reports_and_disables_actions_while_busy(fake):
    at = page("upload.py")
    assert len(at.dataframe[0].value) == 2
    at.selectbox(key="manage_report").select(2).run()   # Wipro is ANALYZING
    assert at.button(key="remove_report").disabled and at.button(key="rerun_report").disabled
    at.selectbox(key="manage_report").select(1).run()
    assert not at.button(key="remove_report").disabled


def test_upload_form_defaults_to_the_latest_finished_financial_year(fake):
    # Indian financial years run April to March, so FY2025-26 (entered as 2026) ends in March 2026.
    today = datetime.date.today()
    expected = today.year if today.month >= 4 else today.year - 1
    assert page("upload.py").number_input[0].value == expected
