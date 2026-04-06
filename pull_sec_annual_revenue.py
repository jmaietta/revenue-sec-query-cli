#!/usr/bin/env python3
"""
Pull annual revenue for issuers listed in a CSV using SEC companyfacts.

Expected input columns:
- Ticker
- Company Name
- Issuer CIK
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT = Path(r"C:\Users\jmaie\OneDrive\Desktop\Misc\CEO Identity-Grid view.csv")
DEFAULT_OUTPUT = PROJECT_DIR / "fy2025_revenue_output.csv"
SEC_COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
DEFAULT_RATE_LIMIT_PER_SECOND = 5.0
DEFAULT_TIMEOUT_SECONDS = 30
DEFAULT_RETRIES = 5
DEFAULT_USER_AGENT = "sec-annual-revenue-tool/0.1 (customize-with-your-email-before-heavy-use)"
ANNUAL_FORMS = {"10-K", "10-K/A", "20-F", "20-F/A", "40-F", "40-F/A"}

PRIORITY_CONCEPTS = [
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "Revenues",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "SalesRevenueNet",
    "SalesRevenueServicesNet",
    "SalesRevenueGoodsNet",
    "OperatingRevenue",
    "RegulatedAndUnregulatedOperatingRevenue",
    "RevenueMineralSales",
    "OilAndGasRevenue",
    "UtilityRevenue",
    "ElectricUtilityRevenue",
    "AdmissionsRevenue",
    "HealthCareOrganizationRevenue",
    "RealEstateRevenueNet",
    "InsuranceServicesRevenue",
    "BrokerageCommissionsRevenue",
    "TotalRevenuesAndOtherIncome",
]

EXCLUDED_CONCEPT_SUBSTRINGS = {
    "PerShare",
    "Deferred",
    "ContractLiability",
    "RemainingPerformanceObligation",
    "Tax",
    "Allowance",
    "Reserve",
    "Cost",
    "Expense",
    "Profit",
    "IncomeTax",
    "Gain",
    "Loss",
    "NoninterestExpense",
    "InterestExpense",
    "NetIncome",
    "ComprehensiveIncome",
}


@dataclass
class RevenueResult:
    ticker: str
    company_name: str
    issuer_cik: str
    target_fiscal_year: int
    revenue_value: str
    revenue_unit: str
    revenue_concept: str
    revenue_taxonomy: str
    selection_method: str
    form: str
    fiscal_year: str
    fiscal_period: str
    period_start: str
    period_end: str
    filed_date: str
    frame: str
    accession: str
    source_url: str
    status: str
    notes: str


class SecClient:
    def __init__(
        self,
        user_agent: str,
        timeout_seconds: int,
        rate_limit_per_second: float,
        retries: int,
    ) -> None:
        self.user_agent = user_agent
        self.timeout_seconds = timeout_seconds
        self.min_interval = 1.0 / rate_limit_per_second if rate_limit_per_second > 0 else 0.0
        self.retries = retries
        self._last_request_at = 0.0

    def get_companyfacts(self, cik: str) -> dict[str, Any]:
        url = SEC_COMPANYFACTS_URL.format(cik=cik.zfill(10))
        return self._get_json(url)

    def get_ticker_map(self) -> dict[str, dict[str, str]]:
        payload = self._get_json(SEC_TICKERS_URL)
        results: dict[str, dict[str, str]] = {}
        for item in payload.values():
            if not isinstance(item, dict):
                continue
            ticker = str(item.get("ticker", "")).strip().upper()
            cik_str = str(item.get("cik_str", "")).strip()
            title = str(item.get("title", "")).strip()
            if ticker and cik_str:
                results[ticker] = {
                    "ticker": ticker,
                    "issuer_cik": cik_str,
                    "company_name": title,
                }
        return results

    def _get_json(self, url: str) -> dict[str, Any]:
        headers = {
            "User-Agent": self.user_agent,
            "Accept-Encoding": "gzip, deflate",
            "Accept": "application/json",
            "Host": "data.sec.gov",
        }
        request = urllib.request.Request(url, headers=headers)

        for attempt in range(1, self.retries + 1):
            self._respect_rate_limit()
            try:
                with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                    self._last_request_at = time.monotonic()
                    payload = response.read()
                    if response.headers.get("Content-Encoding", "").lower() == "gzip" or payload[:2] == b"\x1f\x8b":
                        payload = gzip.decompress(payload)
                    return json.loads(payload.decode("utf-8"))
            except urllib.error.HTTPError as exc:
                self._last_request_at = time.monotonic()
                if exc.code in {429, 500, 502, 503, 504} and attempt < self.retries:
                    time.sleep(self._backoff_seconds(attempt))
                    continue
                body = exc.read().decode("utf-8", errors="replace")
                raise RuntimeError(f"SEC request failed with HTTP {exc.code} for {url}: {body[:300]}") from exc
            except urllib.error.URLError as exc:
                self._last_request_at = time.monotonic()
                if attempt < self.retries:
                    time.sleep(self._backoff_seconds(attempt))
                    continue
                raise RuntimeError(f"SEC request failed for {url}: {exc}") from exc

        raise RuntimeError(f"SEC request failed after {self.retries} attempts for {url}")

    def _respect_rate_limit(self) -> None:
        if self.min_interval <= 0:
            return
        elapsed = time.monotonic() - self._last_request_at
        remaining = self.min_interval - elapsed
        if remaining > 0:
            time.sleep(remaining)

    @staticmethod
    def _backoff_seconds(attempt: int) -> float:
        return min(2 ** (attempt - 1), 16)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Pull annual SEC revenue facts by issuer CIK.")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="Path to the input CSV.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Path to the output CSV.")
    parser.add_argument("--year", type=int, default=2025, help="Target fiscal year, default 2025.")
    parser.add_argument(
        "--user-agent",
        default=DEFAULT_USER_AGENT,
        help="SEC-friendly User-Agent with contact info.",
    )
    parser.add_argument(
        "--rate-limit",
        type=float,
        default=DEFAULT_RATE_LIMIT_PER_SECOND,
        help="Requests per second, default 5.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="Request timeout in seconds, default 30.",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=DEFAULT_RETRIES,
        help="Retry count for transient SEC failures, default 5.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Optional row limit for testing. 0 means all rows.",
    )
    return parser.parse_args()


def load_rows(path: Path, limit: int) -> list[dict[str, str]]:
    raw_text = path.read_text(encoding="utf-8-sig")
    lines = raw_text.splitlines()
    non_empty_lines = [line for line in lines if line.strip()]

    if not non_empty_lines:
        raise ValueError("Input file is empty.")

    first_line = non_empty_lines[0].strip()
    if is_ticker_list_input(first_line, non_empty_lines):
        rows = parse_ticker_list(non_empty_lines)
    else:
        rows = parse_csv_rows(path)

    if limit > 0:
        return rows[:limit]
    return rows


def parse_csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        fieldnames = set(reader.fieldnames or [])
        if "Ticker" not in fieldnames:
            raise ValueError("Input CSV must include a Ticker column.")
        rows = list(reader)
    return rows


def is_ticker_list_input(first_line: str, non_empty_lines: list[str]) -> bool:
    if first_line.lower() == "ticker":
        return True
    if len(non_empty_lines) == 1:
        return is_ticker_token(first_line)
    return all(is_ticker_token(line.strip()) for line in non_empty_lines[: min(10, len(non_empty_lines))])


def is_ticker_token(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9.\-]*", value.strip()))


def parse_ticker_list(non_empty_lines: list[str]) -> list[dict[str, str]]:
    lines = non_empty_lines[:]
    if lines and lines[0].strip().lower() == "ticker":
        lines = lines[1:]

    rows: list[dict[str, str]] = []
    for line in lines:
        ticker = line.strip().upper()
        if not ticker:
            continue
        rows.append({"Ticker": ticker, "Company Name": "", "Issuer CIK": ""})
    return rows


def normalize_cik(raw_cik: str) -> str:
    digits = "".join(ch for ch in (raw_cik or "") if ch.isdigit())
    if not digits:
        raise ValueError("missing issuer CIK")
    return digits


def choose_revenue_fact(companyfacts: dict[str, Any], target_year: int) -> tuple[dict[str, Any] | None, str, str, str]:
    facts = companyfacts.get("facts", {})
    candidates: list[tuple[int, dict[str, Any], str, str, str]] = []

    for taxonomy, concept_map in facts.items():
        if not isinstance(concept_map, dict):
            continue

        for concept_name in PRIORITY_CONCEPTS:
            fact = best_fact_for_concept(concept_map.get(concept_name), target_year)
            if fact:
                candidates.append((priority_score(taxonomy, concept_name, fact, exact_priority=True), fact, taxonomy, concept_name, "priority_list"))

        for concept_name, concept_body in concept_map.items():
            if concept_name in PRIORITY_CONCEPTS:
                continue
            if not is_revenue_like_concept(concept_name):
                continue
            fact = best_fact_for_concept(concept_body, target_year)
            if fact:
                candidates.append((priority_score(taxonomy, concept_name, fact, exact_priority=False), fact, taxonomy, concept_name, "heuristic_fallback"))

    if not candidates:
        return None, "", "", ""

    candidates.sort(key=lambda item: item[0], reverse=True)
    _, fact, taxonomy, concept_name, method = candidates[0]
    return fact, taxonomy, concept_name, method


def best_fact_for_concept(concept_body: Any, target_year: int) -> dict[str, Any] | None:
    if not isinstance(concept_body, dict):
        return None
    units = concept_body.get("units", {})
    unit_facts = units.get("USD", [])
    if not isinstance(unit_facts, list):
        return None

    filtered = [fact for fact in unit_facts if is_target_annual_fact(fact, target_year)]
    if not filtered:
        return None

    filtered.sort(key=fact_sort_key, reverse=True)
    return filtered[0]


def is_target_annual_fact(fact: dict[str, Any], target_year: int) -> bool:
    if not isinstance(fact, dict):
        return False

    form = str(fact.get("form", "")).upper()
    if form not in ANNUAL_FORMS:
        return False

    fy = fact.get("fy")
    if fy is not None:
        try:
            if int(fy) != target_year:
                return False
        except (TypeError, ValueError):
            return False
    else:
        period_end = str(fact.get("end", ""))
        if not period_end.startswith(str(target_year)):
            return False

    fp = str(fact.get("fp", "")).upper()
    if fp and fp not in {"FY", "YTD"}:
        return False

    return "val" in fact


def fact_sort_key(fact: dict[str, Any]) -> tuple[int, int, str, str]:
    form = str(fact.get("form", "")).upper()
    filed = str(fact.get("filed", ""))
    end = str(fact.get("end", ""))
    fp = str(fact.get("fp", "")).upper()
    non_amended = 1 if not form.endswith("/A") else 0
    exact_fy = 1 if fp == "FY" else 0
    return (non_amended, exact_fy, filed, end)


def priority_score(taxonomy: str, concept_name: str, fact: dict[str, Any], exact_priority: bool) -> int:
    score = 0
    taxonomy_upper = taxonomy.upper()
    if taxonomy_upper == "US-GAAP":
        score += 100_000
    elif taxonomy_upper == "IFRS-FULL":
        score += 90_000
    else:
        score += 10_000

    if exact_priority:
        score += 50_000 - PRIORITY_CONCEPTS.index(concept_name) * 500
    else:
        score += 10_000

    form = str(fact.get("form", "")).upper()
    if not form.endswith("/A"):
        score += 1_000

    if str(fact.get("fp", "")).upper() == "FY":
        score += 500

    filed = str(fact.get("filed", "")).replace("-", "")
    if filed.isdigit():
        score += int(filed[-8:])

    return score


def is_revenue_like_concept(concept_name: str) -> bool:
    lower_name = concept_name.lower()
    if any(excluded.lower() in lower_name for excluded in EXCLUDED_CONCEPT_SUBSTRINGS):
        return False

    preferred_fragments = (
        "revenue",
        "revenues",
        "salesrevenue",
        "operatingrevenue",
    )
    return any(fragment in lower_name for fragment in preferred_fragments)


def make_result(row: dict[str, str], target_year: int, fact: dict[str, Any] | None, taxonomy: str, concept_name: str, selection_method: str) -> RevenueResult:
    ticker = (row.get("Ticker") or "").strip()
    company_name = (row.get("Company Name") or "").strip()
    issuer_cik = normalize_cik(row.get("Issuer CIK", ""))

    if fact is None:
        return RevenueResult(
            ticker=ticker,
            company_name=company_name,
            issuer_cik=issuer_cik,
            target_fiscal_year=target_year,
            revenue_value="",
            revenue_unit="",
            revenue_concept="",
            revenue_taxonomy="",
            selection_method="",
            form="",
            fiscal_year="",
            fiscal_period="",
            period_start="",
            period_end="",
            filed_date="",
            frame="",
            accession="",
            source_url="",
            status="not_found",
            notes=f"No matching annual revenue fact found for fiscal year {target_year}.",
        )

    accession = str(fact.get("accn", ""))
    return RevenueResult(
        ticker=ticker,
        company_name=company_name,
        issuer_cik=issuer_cik,
        target_fiscal_year=target_year,
        revenue_value=str(fact.get("val", "")),
        revenue_unit=str(fact.get("uom", fact.get("unit", "USD"))),
        revenue_concept=concept_name,
        revenue_taxonomy=taxonomy,
        selection_method=selection_method,
        form=str(fact.get("form", "")),
        fiscal_year=str(fact.get("fy", "")),
        fiscal_period=str(fact.get("fp", "")),
        period_start=str(fact.get("start", "")),
        period_end=str(fact.get("end", "")),
        filed_date=str(fact.get("filed", "")),
        frame=str(fact.get("frame", "")),
        accession=accession,
        source_url=build_companyfacts_url(issuer_cik),
        status="ok",
        notes="",
    )


def build_companyfacts_url(issuer_cik: str) -> str:
    return SEC_COMPANYFACTS_URL.format(cik=issuer_cik.zfill(10))


def write_results(path: Path, results: list[RevenueResult]) -> None:
    fieldnames = list(RevenueResult.__annotations__.keys())
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for result in results:
            writer.writerow(result.__dict__)


def main() -> int:
    args = parse_args()

    if args.rate_limit <= 0:
        raise ValueError("--rate-limit must be greater than 0")
    if args.retries <= 0:
        raise ValueError("--retries must be greater than 0")

    if args.user_agent == DEFAULT_USER_AGENT:
        print(
            "Warning: using the default User-Agent. Replace it with one that includes your contact info before large SEC pulls.",
            file=sys.stderr,
        )

    rows = load_rows(args.input, args.limit)
    client = SecClient(
        user_agent=args.user_agent,
        timeout_seconds=args.timeout,
        rate_limit_per_second=args.rate_limit,
        retries=args.retries,
    )
    ticker_map: dict[str, dict[str, str]] | None = None

    results: list[RevenueResult] = []
    total = len(rows)

    for index, row in enumerate(rows, start=1):
        ticker = (row.get("Ticker") or "").strip().upper()
        company_name = (row.get("Company Name") or "").strip()
        raw_cik = row.get("Issuer CIK", "")

        try:
            if not raw_cik:
                if ticker_map is None:
                    ticker_map = client.get_ticker_map()
                resolved = ticker_map.get(ticker)
                if not resolved:
                    raise ValueError(f"Ticker {ticker} not found in SEC ticker map.")
                row["Issuer CIK"] = resolved["issuer_cik"]
                if not company_name:
                    row["Company Name"] = resolved["company_name"]
                    company_name = row["Company Name"]
                raw_cik = row["Issuer CIK"]

            issuer_cik = normalize_cik(raw_cik)
            companyfacts = client.get_companyfacts(issuer_cik)
            fact, taxonomy, concept_name, selection_method = choose_revenue_fact(companyfacts, args.year)
            result = make_result(row, args.year, fact, taxonomy, concept_name, selection_method)
        except Exception as exc:  # noqa: BLE001
            issuer_cik = "".join(ch for ch in (raw_cik or "") if ch.isdigit())
            result = RevenueResult(
                ticker=ticker,
                company_name=company_name,
                issuer_cik=issuer_cik,
                target_fiscal_year=args.year,
                revenue_value="",
                revenue_unit="",
                revenue_concept="",
                revenue_taxonomy="",
                selection_method="",
                form="",
                fiscal_year="",
                fiscal_period="",
                period_start="",
                period_end="",
                filed_date="",
                frame="",
                accession="",
                source_url=build_companyfacts_url(issuer_cik) if issuer_cik else "",
                status="error",
                notes=str(exc),
            )

        results.append(result)
        print(f"[{index}/{total}] {ticker or '<missing ticker>'} -> {result.status}", file=sys.stderr)

    write_results(args.output, results)
    print(f"Wrote {len(results)} rows to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
