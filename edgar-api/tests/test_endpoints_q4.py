"""
End-to-end checks that the metrics and summary endpoints still work with
fiscal Q4 derived from a 10-K, using synthetic SEC company facts (no network).

Run with:  cd edgar-api && python -m pytest tests/ -v
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from routers import financial_metrics, narrative_summary  # noqa: E402

CIK = "0000047217"


def _f(start, end, val, form, fp, fy, filed):
    return {"start": start, "end": end, "val": val, "form": form,
            "fp": fp, "fy": fy, "filed": filed, "accn": f"{form}-{end}-{fp}"}


def _year(fy_start, ends, q, ytd6, ytd9, annual, fy, filed_k):
    """One fiscal year of a cumulative (YTD) filer: Q1, Q2/Q3 standalone + YTD, FY."""
    q1, q2, q3 = q
    s2, s3 = ends["q2_start"], ends["q3_start"]
    return [
        _f(fy_start, ends["q1"], q1, "10-Q", "Q1", fy, ends["q1_filed"]),
        _f(s2, ends["q2"], q2, "10-Q", "Q2", fy, ends["q2_filed"]),
        _f(fy_start, ends["q2"], ytd6, "10-Q", "Q2", fy, ends["q2_filed"]),
        _f(s3, ends["q3"], q3, "10-Q", "Q3", fy, ends["q3_filed"]),
        _f(fy_start, ends["q3"], ytd9, "10-Q", "Q3", fy, ends["q3_filed"]),
        _f(fy_start, ends["fy"], annual, "10-K", "FY", fy, filed_k),
    ]


Y25 = dict(q1="2025-01-31", q2="2025-04-30", q3="2025-07-31", fy="2025-10-31",
           q2_start="2025-02-01", q3_start="2025-05-01",
           q1_filed="2025-03-01", q2_filed="2025-06-01", q3_filed="2025-09-01")
Y26 = dict(q1="2026-01-31", q2="2026-04-30", q3="2026-07-31", fy="2026-10-31",
           q2_start="2026-02-01", q3_start="2026-05-01",
           q1_filed="2026-03-01", q2_filed="2026-06-01", q3_filed="2026-09-01")


def _series(v25, v26):
    """v = (q1, q2, q3, q4) per year; builds YTD and annual totals."""
    out = []
    for fy, fy_start, ends, v, filed_k in ((2025, "2024-11-01", Y25, v25, "2025-12-05"),
                                           (2026, "2025-11-01", Y26, v26, "2026-12-04")):
        q1, q2, q3, q4 = v
        out += _year(fy_start, ends, (q1, q2, q3), q1 + q2, q1 + q2 + q3,
                     q1 + q2 + q3 + q4, fy, filed_k)
    return out


REV = _series((1000, 1000, 1000, 1000), (1100, 1100, 1100, 1200))
GP = _series((200, 200, 200, 200), (220, 220, 220, 216))
OI = _series((50, 50, 50, 50), (60, 60, 60, 72))
NI = _series((40, 40, 40, 40), (45, 45, 45, 60))
EPS = [
    _f("2026-05-01", "2026-07-31", 0.45, "10-Q", "Q3", 2026, "2026-09-01"),
    _f("2025-11-01", "2026-10-31", 1.95, "10-K", "FY", 2026, "2026-12-04"),
]

FACTS = {
    "cik": 47217,
    "entityName": "TEST CO",
    "facts": {"us-gaap": {
        "Revenues": {"units": {"USD": REV}},
        "GrossProfit": {"units": {"USD": GP}},
        "OperatingIncomeLoss": {"units": {"USD": OI}},
        "NetIncomeLoss": {"units": {"USD": NI}},
        "EarningsPerShareDiluted": {"units": {"USD/shares": EPS}},
    }},
}


@pytest.fixture()
def client(monkeypatch):
    async def fake_fetch(_cik):
        return FACTS
    monkeypatch.setattr(financial_metrics, "fetch_company_facts", fake_fetch)
    monkeypatch.setattr(narrative_summary, "fetch_company_facts", fake_fetch)
    app = FastAPI()
    app.include_router(financial_metrics.router)
    app.include_router(narrative_summary.router)
    return TestClient(app)


def test_metrics_endpoint_includes_derived_q4(client):
    r = client.get(f"/company/{CIK}/metrics?quarters=8")
    assert r.status_code == 200, r.text
    periods = r.json()["periods"]
    latest = periods[0]
    assert latest["period"] == "2026-10-31"
    assert latest["revenue"] == 1200
    assert latest["revenue_yoy_pct"] == 20.0          # 1200 vs prior-year Q4 1000
    assert round(latest["gross_margin_pct"], 1) == 18.0
    assert round(latest["operating_margin_pct"], 1) == 6.0
    # Q3 is unchanged and still present right behind Q4.
    assert periods[1]["period"] == "2026-07-31"
    assert periods[1]["revenue"] == 1100
    # No duplicate periods.
    assert len({p["period"] for p in periods}) == len(periods)


def test_summary_endpoint_uses_q4_and_new_wording(client):
    r = client.get(f"/company/{CIK}/summary")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["period"] == "2026-10-31"
    # +20% revenue with gross margin down from 20% to 18% → not "broadly stable".
    assert "broadly stable" not in body["summary"]
    assert "gross margin came under pressure" in body["summary"]
