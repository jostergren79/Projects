# Derived Metric Methodology

This document catalogs every instance where this application applies its own logic
to transform, derive, or classify financial data beyond what SEC EDGAR reports directly.
It exists so that users and developers can evaluate the methodology and understand
exactly what they are looking at.

**Rule of thumb:** if a field in the API or UI says "Derived", "Stale", or carries a
trend arrow or classification label, its source and logic are described here.

---

## 1. XBRL Concept Selection

**File:** `edgar-api/routers/financial_metrics.py` — `_select_best_concept_with_rows()`

SEC filers use different XBRL tag names for the same underlying line item. For example,
revenue may be tagged as `Revenues`, `RevenueFromContractWithCustomerExcludingAssessedTax`,
`SalesRevenueNet`, or several others depending on the company and filing year.

**What we do:** For each metric (revenue, gross profit, operating income, net income, EPS),
we evaluate a priority list of known XBRL concepts and select the best available one using
this scoring order:

1. Recency — concept has data within the last 550 days
2. 10-Q coverage — concept appears in quarterly filings (not only annuals)
3. Row volume — more data points preferred

If no recent concept is found, we fall back to the most recent stale concept and label
the metric `reported_stale`.

**Priority lists used:**

| Metric | Concepts tried (in order) |
|--------|--------------------------|
| Revenue | `Revenues`, `RevenueFromContractWithCustomerExcludingAssessedTax`, `SalesRevenueNet`, `RevenueFromContractWithCustomerIncludingAssessedTax`, `SalesRevenueGoodsNet`, `RegulatedAndUnregulatedOperatingRevenue`, `RealEstateRevenueNet` |
| Gross Profit | `GrossProfit` |
| Cost of Revenue | `CostOfGoodsAndServicesSold`, `CostOfRevenue`, `CostOfGoodsSold`, `CostOfProductsSold` |
| Operating Income | `OperatingIncomeLoss`, `IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest` |
| Net Income | `NetIncomeLoss`, `ProfitLoss` |
| EPS Diluted | `EarningsPerShareDiluted`, `DilutedEarningsPerShare` |

---

## 2. Quarterly Normalization (YTD Differencing)

**File:** `edgar-api/routers/financial_metrics.py` — `_normalize_row_to_quarter_value()`

Some filers report Q2 and Q3 in their 10-Q as cumulative year-to-date totals (6-month,
9-month) rather than standalone quarter amounts. SEC EDGAR stores whatever the filer
submitted, so a mix of formats can appear in the same company's history.

**What we do:** When a Q2 or Q3 row's duration exceeds 120 days (the heuristic for
"this looks cumulative"), we subtract the preceding period:

- Q2 standalone = Q2 YTD − Q1
- Q3 standalone = Q3 YTD − Q2 YTD

A row is considered a single quarter when its inclusive day span falls between 70 and
120 days. Rows that cannot be normalized (e.g., missing the prior period for differencing)
are excluded rather than shown with potentially wrong values.

**Pairing the cumulative base (v1.7.3 fix).** The "preceding period" to subtract is matched
on `(start_date, fp)`, **not** `(fy, fp)`. Later 10-Q filings embed prior-year comparative
periods re-tagged with the current filing's `fy` label, so a `(fy, fp)` key could select a
prior-year cumulative as the differencing base — producing impossible per-quarter values
(e.g., Micron showed ~$3.3B/qtr instead of ~$2.8B, with wildly wrong YoY %). YTD rows
within one fiscal year always share that year's start date, so keying on `start_date` pairs
them unambiguously regardless of how EDGAR tags the `fy` field.

**Fiscal Q4 from the 10-K (v1.7.6).** There is no Q4 10-Q; the fourth quarter only
exists inside the 10-K's annual total. An annual `FY` row (350–380 days) is converted to
a standalone Q4 value:

- Q4 standalone = FY total − Q3 YTD (9-month row, 250–290 days, same `start_date`)

Derived rows are relabeled `fp = "Q4"`, carry `derived_q4 = true`, and are kept by
`_prefer_quarterly_filing_rows()` alongside 10-Q rows. Per-share concepts (EPS, unit
`USD/shares`) are never derived this way because per-share values do not subtract
cleanly; Q4 EPS shows as unavailable. If the filer has no 9-month YTD row (it reports
standalone quarters only), Q4 is not derived. Before v1.7.6, annual rows were dropped,
so a company that had just filed its 10-K showed its Q3 as the latest quarter.

**Context identity (v1.7.6).** Rows are deduplicated on
`(period, start, fy, fp, form, frame)`. Including `start` keeps a standalone quarter and
its YTD total apart when EDGAR omits `frame`; both are needed for differencing. When both
yield a value for the same quarter-end, the standalone quarter fact is preferred.

---

## 3. Gross Profit Derivation

**File:** `edgar-api/routers/financial_metrics.py` — main metrics loop, `gross_profit_source`

Some companies do not file a `GrossProfit` XBRL concept (common in industries such as
financial services, real estate, and some technology companies). When direct gross profit
is unavailable for a given period, we derive it:

```
gross_profit = revenue − cost_of_revenue
```

This value is labeled `derived_from_cost_of_revenue` in the `metric_sources` field of
the API response and shown as "Derived" in the Metric Trust panel on the dashboard.
When this label appears, the gross margin figure is our calculation, not a reported value.

---

## 4. Margin Calculations

**File:** `edgar-api/routers/financial_metrics.py` — `_calculate_margin_pct()`

All percentage margin fields are computed by this service:

```
gross_margin_pct      = gross_profit      / revenue × 100
operating_margin_pct  = operating_income  / revenue × 100
net_margin_pct        = net_income        / revenue × 100
```

These are standard financial ratios. The inputs (revenue, gross profit, etc.) come from
SEC EDGAR; only the division and rounding are applied here. If any input is unavailable
the margin is returned as `null` rather than estimated.

---

## 5. Year-Over-Year Revenue Growth

**File:** `edgar-api/routers/financial_metrics.py` — `_find_prior_year_comparable_period()`, `_calculate_yoy_growth_pct()`

**What we do:** For each quarterly period, we locate the best same-quarter prior-year
period to compare against. Because fiscal quarter-end dates can shift by a few days
year over year (e.g., 2026-03-28 vs 2025-03-29), we use a ±10-day tolerance window
centered on exactly one year prior.

```
revenue_yoy_pct = (current_revenue − prior_revenue) / |prior_revenue| × 100
```

If no prior-year comparable period is found within the tolerance window, the YoY field
is returned as `null` rather than using a mismatched period.

---

## 6. Profitability Profile Classification

**File:** `edgar-api/routers/financial_metrics.py` — `_build_profitability_profile()`

To guide display decisions on the frontend, we classify each company into a profitability
model:

| Condition | Primary metric shown | Reason label |
|-----------|---------------------|--------------|
| Gross margin data is available | `gross_margin_pct` | `gross_margin_available` |
| Entity name contains BANK, BANC, FINANCIAL, CAPITAL, INSURANCE, or TRUST | `operating_margin_pct` | `financial_model_or_non_cogs_reporter` |
| No cost-of-revenue concept found | `operating_margin_pct` | `cost_of_revenue_not_reported` |
| Gross margin unavailable for other reasons | `operating_margin_pct` | `gross_margin_unavailable_for_recent_periods` |

This classification is heuristic. The keyword list for financial entities is a
best-effort approximation and will not catch every bank holding company or insurance
group.

---

## 7. Metric Source Labels

**File:** `edgar-api/routers/financial_metrics.py` — `_label_metric_source()`

Every metric in the API response carries a `metric_sources` field that indicates how
the value was obtained:

| Label | Meaning |
|-------|---------|
| `reported` | Value taken directly from the company's SEC filing |
| `derived_from_cost_of_revenue` | Gross profit computed as revenue minus cost of revenue (see §3) |
| `reported_stale` | Reported value, but the latest period is more than 550 days old |
| `not_available` | No usable data found for this metric and period |

The 550-day threshold (roughly 6 fiscal quarters) is our judgment of when data is
too old to be reliable for trend analysis.

---

## 8. Statistical Exception Flags (Z-Score)

**File:** `edgar-api/routers/anomaly_flags.py`

**What we do:** For the most recent quarter, we compute how many standard deviations
each margin metric is from the company's own trailing 8-quarter mean.

```
z = (latest_value − mean_of_trailing_history) / stdev_of_trailing_history
```

A minimum of 4 historical data points is required before a z-score is computed.

| |z| threshold | Severity label |
|---|---|
| ≥ 2.0 and < 3.0 | MEDIUM |
| ≥ 3.0 | HIGH |

**Metrics flagged:** Gross Margin %, Operating Margin %, Net Margin %, Revenue Growth YoY %

This is a purely statistical test against the company's own history — it does not
compare to industry peers or any external benchmark. A HIGH flag means the latest
quarter is an unusual result for *this company*, not necessarily for its sector.

---

## 9. Filing Stress Score

**File:** `edgar-api/routers/company_lookup.py` — `_build_anomaly_signals()`

A composite 0–100 score that aggregates structural signals from SEC filing metadata
and XBRL coverage. It is **not** a financial performance score — it measures how
unusual the company's filing posture and data coverage appear.

**Scoring formula:**

| Signal | Condition | Points |
|--------|-----------|--------|
| Base | Always | 20 |
| Filing Velocity | 2+ 8-K filings within 10 days, or 8-K filed within 14 days of a 10-Q | +30 |
| XBRL Concept Count | ≥ 450 concepts | +10 |
| | ≥ 300 concepts | +5 |
| | < 300 concepts | +0 |
| Key Concept Coverage | All core concepts present | +15 |
| | One or more missing | +7 |
| Normalized Mapping | 4 or 5 of 5 core concepts mapped | +15 |
| | Fewer than 4 mapped | +6 |
| Peer Context | SIC code and exchange both present | +10 |

**Status thresholds:** ELEVATED ≥ 70 · MODERATE ≥ 40 · LOW < 40

**Limitation:** Filing bursts are heuristic. A legitimate restatement or voluntary
disclosure can trigger an ELEVATED score with no negative implication.

---

## 10. Natural Language Summary

**File:** `edgar-api/routers/narrative_summary.py`

The one-paragraph summary displayed under each company name is generated by
rules-based logic — it is not AI-generated or sourced from any external narrative.

**Outlook sentence logic:**

| Condition | Sentence appended |
|-----------|------------------|
| Revenue YoY < −5% | "The quarter reflected revenue pressure, with top-line results below prior-year levels." |
| Revenue YoY < 0% (and not < −5%) | "The quarter reflected modest revenue headwinds relative to the prior year." |
| Revenue YoY ≥ +5% AND gross margin expanded YoY | "Overall, the quarter reflected strong top-line momentum with improving profitability." |
| Revenue YoY ≥ +5% AND gross margin contracted YoY | "Revenue grew, but gross margin came under pressure relative to the prior year." |
| Revenue YoY ≥ +5% AND gross margin roughly flat (< 0.3pp change) | "Revenue grew with gross margin roughly in line with the prior year." |
| 0% ≤ Revenue YoY < +5% AND gross margin contracted YoY | "Revenue was roughly flat, with gross margin pressure relative to the prior year." |
| 0% ≤ Revenue YoY < +5% otherwise | "Results were broadly stable relative to the prior year." |

(v1.7.6: before this, any non-negative revenue growth without margin expansion read
"broadly stable", including +19,000% growth with a 52pp gross margin contraction.)

All other sentences in the summary (revenue amount, margin direction, EPS) are
constructed by substituting computed values into fixed templates. No inference or
generation is involved.

**Bottom-line wording:** the net income sentence reads "Net income was $X" when net
income is ≥ 0 and "Net loss was $X" (positive magnitude, with the word "loss" carrying
the sign) when it is negative. Dollar figures (`_fmt_currency`) preserve their sign, so
a negative value renders with a leading "−" rather than as a bare positive magnitude.
Margins are rendered as signed percentages, so negative operating/gross margins already
display correctly.

---

## 11. Recent Filers Discovery

**File:** `edgar-api/edgar_client.py` — `fetch_recent_filers()`  
**Endpoint:** `GET /feed/recent`

**What we do:** Query the SEC EDGAR full-text search API (EFTS) for 10-Q and 10-K
filings within a configurable look-back window (default 14 days):

```
https://efts.sec.gov/LATEST/search-index
  ?q=""&forms=10-Q,10-K&dateRange=custom&startdt=...&enddt=...
```

The EFTS response returns one record per file within each filing (exhibits, cover
pages, etc.), so results are deduplicated by CIK. Company name is extracted from
the `display_names` field which takes the form `"Company Name  (TICKER)  (CIK XXXXXXXXXX)"` —
we split on `"  ("` and take the first segment.

The frontend requests up to 80 candidates (`limit=80`) to ensure enough companies
are available to fill both signal board columns.

**Limitation:** EFTS returns up to 100 records per request. With deduplication the
practical limit is roughly 30–80 unique companies per 14-day window depending on
filing volume. High-volume filing periods (e.g., earnings season) will surface more.

---

## 12. Signal Board: Strengthening / Weakening

**File:** `edgar-frontend/edgar.html` — `scoreCompany()`

The two-column signal board on the home page is the only logic applied entirely
on the frontend (in the browser). It classifies each recently-filed company using
three signals derived from the most recent two quarters returned by the metrics API.

**Signal model:**

| # | Signal | Positive (+1) | Negative (−1) |
|---|--------|--------------|---------------|
| 1 | Revenue Growth YoY | `revenue_yoy_pct ≥ 0` | `revenue_yoy_pct < 0` |
| 2 | Gross Margin trend | `gross_margin_pct` rose vs. prior quarter | `gross_margin_pct` fell vs. prior quarter |
| 3 | Operating Margin trend | `operating_margin_pct` rose vs. prior quarter | `operating_margin_pct` fell vs. prior quarter |

Net score = sum of votes (range: −3 to +3).

**Classification:**

| Net Score | Column |
|-----------|--------|
| > 0 | STRENGTHENING |
| < 0 | WEAKENING |
| = 0 | Excluded (mixed signals) |

**Signals 2 and 3** compare the latest quarter to the immediately prior quarter
(not the year-ago quarter), capturing recent directional momentum rather than
cyclical or seasonal patterns.
The board labels these chips "Gross Margin QoQ" and "Op Margin QoQ" (v1.7.6) so they
are not read as the year-over-year margin changes shown on the company dashboard.

**Display cap and ordering:**

The board fetches up to 80 recent filers from `/feed/recent`. Within each column,
companies are sorted by filing date descending (most recently filed first) and
capped at **10 per column**, giving a maximum of 20 rows total. If fewer than 10
companies score into a column during a quiet filing period, all available entries
are shown.

The chronological ordering means the board reflects the freshest available filings,
not the highest-scoring ones. Score magnitude is shown on each row for reference
but does not affect order or inclusion.

**This is a momentum signal, not a valuation.** A company in WEAKENING may be
attractively priced; a company in STRENGTHENING may already reflect good news.
Always verify with primary SEC filings before making investment decisions.

---

## 13. Email Alert Polling Schedule

**File:** `edgar-api/scheduler.py` — `run_alert_check()`

**What we do:** A background job (APScheduler) polls SEC EDGAR for new filings
on behalf of Pro+ users during active filing hours.

**Schedule:** Every 60 minutes, Monday–Friday, 08:00–18:00 US/Eastern.

**Rationale:** SEC EDGAR accepts and publishes filings in real time throughout
the day. Analysis of acceptance timestamps across major filers shows the
practical filing window is roughly 06:00–18:00 ET, with the bulk of material
filings (10-Q, 10-K, 8-K) arriving between 10:00–16:00 ET. An hourly cadence
within the 08:00–18:00 ET window catches new filings promptly while
respecting SEC rate limits and avoiding unnecessary overnight polling.

**Coverage by time zone at the 08:00–18:00 ET window:**

| Time zone | Local equivalent |
|-----------|-----------------|
| Eastern (ET) | 8:00 AM – 6:00 PM |
| Central (CT) | 7:00 AM – 5:00 PM |
| Mountain (MT) | 6:00 AM – 4:00 PM |
| Pacific (PT) | 5:00 AM – 3:00 PM |

**New filing detection:** For each watched company, we compare the most recent
`acceptanceDateTime` in the EDGAR `submissions` endpoint against the last
`checked_at` timestamp stored in the `alert_log` table. A filing is considered
"new" if its acceptance time is after the last check for that
`(customer_id, cik)` pair.

---

## 14. Email Alert Trigger Conditions

**File:** `edgar-api/scheduler.py` — `_should_alert()`

An alert email is sent to a Pro+ user for a watched company only when **both**
of the following are true:

1. **A new filing has been detected** since the last check (see §13).
2. **At least one anomaly signal is present** in the most recent data:
   - One or more z-score exception flags at MEDIUM (|z| ≥ 2.0) or HIGH (|z| ≥ 3.0) severity (see §8), **or**
   - Filing Stress Score status is ELEVATED (score ≥ 70) (see §9).

A new filing with no anomalies does not trigger an alert. Anomalies with no
new filing do not trigger an alert — the assumption is the user has already
seen existing flags on the dashboard.

**Deduplication:** The `alert_log` table records every sent alert keyed by
`(customer_id, cik, accession_number)`. The same filing accession number will
never produce a second alert for the same user, regardless of how many polling
cycles run while that filing remains the most recent one.

**Tier gate:** Alert sending is gated on the user's `tier` field in the `users`
table being `pro_plus`. Pro ($19.00/mo) users have access to the dashboard
anomaly flags but do not receive email alerts.

**Alert email content:**
- Company name and ticker
- Filing type and acceptance date
- Filing Stress Score and status
- All active exception flags with z-score and severity
- Direct link to `https://www.edgarwolf.com` pre-populated with the company

---

## 15. Alert Log and State Management

**File:** `edgar-api/cache.py` — `alert_log` table

The `alert_log` table is the source of truth for alert delivery state. Schema:

| Column | Type | Description |
|--------|------|-------------|
| `customer_id` | TEXT | Stripe customer ID of the recipient |
| `cik` | TEXT | CIK of the watched company |
| `accession_number` | TEXT | EDGAR accession number of the triggering filing |
| `sent_at` | INTEGER | Unix timestamp of when the alert was dispatched |

Primary key is `(customer_id, cik, accession_number)`.

**Last-checked tracking:** The most recent `sent_at` per `(customer_id, cik)`
also serves as the "last checked" marker — if no alert was warranted on the
most recent poll, a `checked_at` row is written with a null `accession_number`
so the next poll knows where to start. This prevents re-evaluating the same
filing window repeatedly.

---

## 16. Weekly Filing Stress Digest

**File:** `edgar-api/scheduler.py` — `run_weekly_digest()`, `_build_digest_rankings()`

A weekly email surfacing the most statistically unusual large-cap filings of the
past week. Distinct from Pro+ alerts (§13–14): alerts are per-filing and scoped
to a user's watchlist; the digest is a marketwide, weekly, top-N read open to
**all tiers**.

### Schedule
Sundays at 08:00 US/Eastern (`CronTrigger(day_of_week="sun", hour=8)`), on the
same `AsyncIOScheduler` as the alert job. `max_instances=1`,
`misfire_grace_time=3600`.

### Candidate universe
The **S&P 100** (~100 large, recognizable names), hardcoded as `_SP100` in
`scheduler.py` using SEC `company_tickers` ticker formatting (e.g. `BRK-B`).
Tickers absent from the SEC map are skipped. The set is bounded so the weekly
scan stays well under SEC rate limits (2.0s between companies, per §13).

Rationale: a true "every filer this week" universe (hundreds–thousands of
companies) is infeasible within SEC rate limits and XBRL compute. A curated
large-cap set yields a credible, recognizable digest at bounded cost. Expanding
the universe (e.g. S&P 500) is a future option.

### Selection algorithm
1. Fetch the SEC ticker→CIK map once (cached).
2. For each S&P 100 company, fetch submissions and find the most recent
   **material filing** (10-Q / 10-K / 8-K, per §13's `_MATERIAL_FORMS`) whose
   `filingDate` falls within the trailing **7 days** (`_DIGEST_WINDOW_DAYS`).
3. For companies that filed in-window, compute the Filing Stress Score (§9) and
   z-score flags (§8) via the live `company_anomalies` / `company_flags`
   functions — the same code paths the UI and alerts use.
4. Rank by FSS descending; take the top **10** (`_DIGEST_TOP_N`).

Only in-window companies are scored, so XBRL compute is incurred for the active
subset only (typically far fewer than 100 in a given week).

### Empty-week handling
If no S&P 100 company filed a material form in the window, the job logs
`EVENT digest_skipped reason=no_filings` and sends nothing — never an empty
digest. If fewer than 10 qualify, the digest contains however many did.

### Delivery
Sent to every active (`unsubscribed_at IS NULL`) row in `digest_subscribers`,
one email each with a per-recipient one-click unsubscribe link. The ranked list
is identical across recipients. Telemetry: `EVENT digest_start`,
`EVENT digest_sent recipients=… companies=…`, `EVENT digest_skipped`.

### Subscription sources
- **Anonymous / Standard:** email-capture form on the in-app banner →
  `POST /digest/subscribe`.
- **Signed-in Pro / Pro+:** one-click button → `POST /digest/subscribe-me`,
  which resolves the subscriber email server-side from the session cookie's
  `customer_id` (local `users` table, Stripe fallback) so no address is typed or
  exposed to the client.
