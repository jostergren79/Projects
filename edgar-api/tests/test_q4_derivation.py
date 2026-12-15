"""
Tests for fiscal Q4 derivation from 10-K annual totals.

Run with:  cd edgar-api && python -m pytest tests/ -v
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from routers.financial_metrics import (  # noqa: E402
    _extract_quarterly_rows_for_concept,
    _prefer_quarterly_filing_rows,
)


def _fact(start, end, val, form, fp, fy, filed):
    return {"start": start, "end": end, "val": val, "form": form,
            "fp": fp, "fy": fy, "filed": filed, "accn": f"{form}-{end}"}


def _facts(concept, unit, items):
    return {"facts": {"us-gaap": {concept: {"units": {unit: items}}}}}


# Fiscal year Nov 1 2025 to Oct 31 2026, like HP.
FY_START = "2025-11-01"
CUMULATIVE_FILER = [
    _fact(FY_START, "2026-01-31", 100.0, "10-Q", "Q1", 2026, "2026-03-01"),
    _fact(FY_START, "2026-04-30", 210.0, "10-Q", "Q2", 2026, "2026-06-01"),   # 6M YTD
    _fact("2026-02-01", "2026-04-30", 110.0, "10-Q", "Q2", 2026, "2026-06-01"),
    _fact(FY_START, "2026-07-31", 330.0, "10-Q", "Q3", 2026, "2026-09-01"),   # 9M YTD
    _fact("2026-05-01", "2026-07-31", 120.0, "10-Q", "Q3", 2026, "2026-09-01"),
    _fact(FY_START, "2026-10-31", 460.0, "10-K", "FY", 2026, "2026-12-04"),   # annual
]


def test_q4_is_derived_from_10k_annual_minus_9m_ytd():
    rows = _extract_quarterly_rows_for_concept(_facts("Revenues", "USD", CUMULATIVE_FILER), "Revenues")
    rows = _prefer_quarterly_filing_rows(rows)
    by_period = {r["period"]: r for r in rows}

    assert rows[0]["period"] == "2026-10-31", "latest quarter should be fiscal Q4 from the 10-K"
    q4 = by_period["2026-10-31"]
    assert q4["value"] == 130.0
    assert q4["fp"] == "Q4"
    assert q4["derived_q4"] is True
    # Existing quarters are unchanged.
    assert by_period["2026-07-31"]["value"] == 120.0
    assert by_period["2026-04-30"]["value"] == 110.0
    assert by_period["2026-01-31"]["value"] == 100.0


def test_q4_not_derived_without_matching_9m_ytd():
    items = [f for f in CUMULATIVE_FILER if not (f["fp"] == "Q3" and f["start"] == FY_START)]
    rows = _extract_quarterly_rows_for_concept(_facts("Revenues", "USD", items), "Revenues")
    assert "2026-10-31" not in {r["period"] for r in rows}


def test_q4_not_derived_for_per_share_values():
    items = [
        _fact(FY_START, "2026-07-31", 1.80, "10-Q", "Q3", 2026, "2026-09-01"),
        _fact("2026-05-01", "2026-07-31", 0.72, "10-Q", "Q3", 2026, "2026-09-01"),
        _fact(FY_START, "2026-10-31", 2.60, "10-K", "FY", 2026, "2026-12-04"),
    ]
    rows = _extract_quarterly_rows_for_concept(
        _facts("EarningsPerShareDiluted", "USD/shares", items), "EarningsPerShareDiluted")
    assert "2026-10-31" not in {r["period"] for r in rows}
