"""Thin EDGAR Form 4 parser — fetch + parse + summarize public insider filings.

Reads SEC EDGAR Form 4 (insider transaction) filings and prints a small
human-readable summary. Public data only; no signals, no recommendations.

Data sources (all free, public, no key):
  * Submissions index: https://data.sec.gov/submissions/CIK##########.json
  * Ticker -> CIK map: https://www.sec.gov/files/company_tickers.json
  * Filing documents: https://www.sec.gov/Archives/edgar/data/<cik>/<accession>/<doc>

SEC fair-access rules (https://www.sec.gov/os/webmaster-faq):
  * Send a descriptive User-Agent with a contact address. The default here
    is a placeholder — set EDGAR_USER_AGENT to your own before running.
  * No more than 10 requests/second. This module stays far below that:
    a default run makes 2-4 requests (submissions index + filing XML,
    plus a filing-index lookup when the primary document is the XSL
    display HTML instead of raw XML), and it pauses briefly between
    requests.

Usage:
    python -m form4 AAPL            # ticker (1 extra lookup request)
    python -m form4 0000320193      # CIK, 10 digits, zero-padded
    python -m form4 AAPL --limit 3  # up to 3 recent Form 4 filings

Exit codes: 0 on success with at least one parsed transaction, 1 on
network failure or when no parseable transactions are found. This module
never fabricates a transaction — if a filing has none, it says so.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import xml.etree.ElementTree as ET

import requests

# SEC requires a descriptive User-Agent with a contact address. This is a
# placeholder — set EDGAR_USER_AGENT to your own before running for real.
DEFAULT_USER_AGENT = "edgar-form4-parser/0.1 (contact: example@example.com)"

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"

# Small pause between requests; EDGAR allows 10/sec, we stay far below.
REQUEST_PAUSE_S = 0.15

# Transaction codes seen in Form 4 non-derivative tables.
TRANSACTION_CODE_MEANING = {
    "P": "open-market purchase",
    "S": "open-market sale",
    "A": "grant/award",
    "M": "exercise of derivative",
    "G": "gift",
    "J": "other",
}


class EdgarError(RuntimeError):
    """Raised when EDGAR cannot be reached or returns something unusable."""


def _user_agent() -> str:
    return os.environ.get("EDGAR_USER_AGENT", DEFAULT_USER_AGENT)


def _polite_get(url: str) -> requests.Response:
    """One GET with the required User-Agent header and a polite pause."""
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": _user_agent(), "Accept-Encoding": "gzip, deflate"},
            timeout=30,
        )
    except requests.RequestException as exc:
        raise EdgarError(f"could not reach EDGAR ({url}): {exc}") from exc
    time.sleep(REQUEST_PAUSE_S)
    if resp.status_code != 200:
        raise EdgarError(f"EDGAR returned HTTP {resp.status_code} for {url}")
    return resp


def resolve_cik(identifier: str) -> str:
    """Turn a ticker (e.g. 'AAPL') or CIK ('320193', '0000320193') into a 10-digit CIK.

    A ticker costs one extra request (the company_tickers.json map); a CIK
    costs none.
    """
    identifier = identifier.strip()
    if identifier.isdigit():
        return identifier.zfill(10)
    resp = _polite_get(TICKERS_URL)
    try:
        entries = resp.json().values()
    except ValueError as exc:
        raise EdgarError("company_tickers.json did not parse as JSON") from exc
    wanted = identifier.upper()
    for entry in entries:
        if entry.get("ticker", "").upper() == wanted:
            return str(entry["cik_str"]).zfill(10)
    raise EdgarError(f"ticker {identifier!r} not found in EDGAR company tickers")


def fetch_recent_form4(cik: str, limit: int = 1) -> list[dict]:
    """Return up to `limit` recent Form 4 filings for a 10-digit CIK.

    Each entry: accession_number, filing_date, primary_document, url.
    One request (the submissions index).
    """
    resp = _polite_get(SUBMISSIONS_URL.format(cik=cik))
    try:
        data = resp.json()
    except ValueError as exc:
        raise EdgarError("submissions JSON did not parse") from exc
    recent = data.get("filings", {}).get("recent", {})
    out: list[dict] = []
    for acc, form, fdate, doc in zip(
        recent.get("accessionNumber", []),
        recent.get("form", []),
        recent.get("filingDate", []),
        recent.get("primaryDocument", []),
    ):
        if form != "4":
            continue
        out.append(
            {
                "accession_number": acc,
                "filing_date": fdate,
                "primary_document": doc,
                "url": ARCHIVES_URL.format(
                    cik=int(cik), accession=acc.replace("-", ""), document=doc
                ),
            }
        )
        if len(out) >= limit:
            break
    return out


def _text(elem: ET.Element | None, path: str) -> str | None:
    """Text of elem.find(path), or None when the element is missing/empty."""
    if elem is None:
        return None
    found = elem.find(path)
    if found is None or found.text is None:
        return None
    return found.text.strip()


def _number(text: str | None) -> float | None:
    if text is None:
        return None
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


def parse_form4_xml(xml_text: str) -> dict:
    """Parse one Form 4 XML document into a summary dict.

    Returns issuer + reporting-owner info and a list of non-derivative
    transactions. A transaction with no price (e.g. a grant) gets
    price_per_share=None and value=None — never a made-up price.
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"not parseable Form 4 XML: {exc}") from exc

    owner_rel = root.find("reportingOwner/reportingOwnerRelationship")
    roles: list[str] = []
    title: str | None = None
    if owner_rel is not None:
        if _text(owner_rel, "isDirector") == "1":
            roles.append("Director")
        if _text(owner_rel, "isOfficer") == "1":
            roles.append("Officer")
        if _text(owner_rel, "isTenPercentOwner") == "1":
            roles.append("10% Owner")
        title = _text(owner_rel, "officerTitle")

    owner_name = _text(root, "reportingOwner/reportingOwnerId/rptOwnerName")

    transactions: list[dict] = []
    for txn in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        shares = _number(_text(txn, "transactionAmounts/transactionShares/value"))
        price = _number(_text(txn, "transactionAmounts/transactionPricePerShare/value"))
        owned_after = _number(
            _text(txn, "postTransactionAmounts/sharesOwnedFollowingTransaction/value")
        )
        code = _text(txn, "transactionCoding/transactionCode")
        transactions.append(
            {
                "owner_name": owner_name,
                "security_title": _text(txn, "securityTitle/value"),
                "transaction_date": _text(txn, "transactionDate/value"),
                "transaction_code": code,
                "code_meaning": TRANSACTION_CODE_MEANING.get(code or "", "other"),
                "shares": shares,
                "price_per_share": price,
                # Value is shares x price only when both are known.
                "value": (shares * price) if (shares is not None and price is not None) else None,
                "acquired_or_disposed": _text(
                    txn, "transactionAmounts/transactionAcquiredDisposedCode/value"
                ),
                "shares_owned_after": owned_after,
                "ownership_form": _text(txn, "ownershipForm/value"),
            }
        )

    return {
        "issuer_name": _text(root, "issuer/issuerName"),
        "issuer_cik": _text(root, "issuer/issuerCik"),
        "issuer_symbol": _text(root, "issuer/issuerTradingSymbol"),
        "owner_name": owner_name,
        "owner_title": title,
        "owner_roles": roles,
        "transactions": transactions,
    }


def extract_embedded_xml(text: str) -> str | None:
    """Pull the <XML>...</XML> block out of a .txt submission, if present.

    Older filings ship as a plain-text submission with the ownership
    document embedded between <XML> tags. Returns None when there is no
    such block.
    """
    start = text.find("<XML>")
    end = text.find("</XML>", start)
    if start == -1 or end == -1:
        return None
    return text[start + len("<XML>") : end].strip()


def find_raw_xml_url(cik: str, accession_number: str) -> str | None:
    """Find the raw .xml document in a filing via its index.json.

    The submissions index often lists the XSL-rendered display copy
    (xslF345X06/form4.xml), which is HTML, not the raw ownership XML.
    The raw XML usually sits at the accession root next to it.
    Returns None when no suitable .xml file is listed.
    """
    accession = accession_number.replace("-", "")
    url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession}/index.json"
    resp = _polite_get(url)
    try:
        items = resp.json()["directory"]["item"]
    except (ValueError, KeyError):
        return None
    for item in items:
        name = item.get("name", "")
        if name.endswith(".xml") and "xslF345X06" not in name and "index" not in name:
            return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession}/{name}"
    return None


def fetch_filing_xml(cik: str, filing: dict) -> str:
    """Fetch one filing's ownership XML, working around EDGAR's layouts.

    Tries, in order: the primary document as-is; an <XML> block embedded
    in a .txt submission; the raw .xml file listed in the filing index.
    Raises ValueError when no parseable ownership XML can be found.
    """
    resp = _polite_get(filing["url"])
    text = resp.text
    try:
        ET.fromstring(text)
        return text  # primary document is already clean XML
    except ET.ParseError:
        pass
    embedded = extract_embedded_xml(text)
    if embedded is not None:
        return embedded
    raw_url = find_raw_xml_url(cik, filing["accession_number"])
    if raw_url is not None:
        return _polite_get(raw_url).text
    raise ValueError(
        f"no parseable ownership XML found for filing {filing['accession_number']}"
    )


def get_form4_transactions(identifier: str, limit: int = 1) -> list[dict]:
    """Fetch recent Form 4 filings for a ticker/CIK and parse their transactions.

    Returns a flat list of transaction dicts, each tagged with its filing
    date and accession number. Returns [] when the company has no recent
    Form 4 filings or none of them contain parseable transactions.
    """
    cik = resolve_cik(identifier)
    filings = fetch_recent_form4(cik, limit=limit)
    out: list[dict] = []
    for filing in filings:
        try:
            xml_text = fetch_filing_xml(cik, filing)
            parsed = parse_form4_xml(xml_text)
        except (ValueError, EdgarError) as exc:
            print(
                f"Warning: skipping filing {filing['accession_number']}: {exc}",
                file=sys.stderr,
            )
            continue
        for txn in parsed["transactions"]:
            out.append(
                {
                    **txn,
                    "issuer_name": parsed["issuer_name"],
                    "issuer_symbol": parsed["issuer_symbol"],
                    "owner_name": parsed["owner_name"],
                    "owner_title": parsed["owner_title"],
                    "filing_date": filing["filing_date"],
                    "accession_number": filing["accession_number"],
                }
            )
    return out


def format_table(transactions: list[dict]) -> str:
    """Render transactions as a small fixed-width table."""
    lines = [
        f"{'DATE':<12}{'INSIDER':<22}{'CODE':<6}{'SHARES':>12}{'PRICE':>10}{'VALUE':>14}{'OWNED AFTER':>13}",
        "-" * 89,
    ]
    for txn in transactions:
        shares = txn["shares"]
        price = txn["price_per_share"]
        value = txn["value"]
        owned = txn["shares_owned_after"]
        shares_s = f"{shares:,.0f}" if shares is not None else ""
        price_s = f"${price:,.2f}" if price is not None else "—"
        value_s = f"${value:,.2f}" if value is not None else "—"
        owned_s = f"{owned:,.0f}" if owned is not None else ""
        lines.append(
            f"{txn['transaction_date'] or '':<12}"
            f"{(txn['owner_name'] or '')[:21]:<22}"
            f"{txn['transaction_code'] or '':<6}"
            f"{shares_s:>12}{price_s:>10}{value_s:>14}{owned_s:>13}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Summarize recent SEC EDGAR Form 4 insider transactions."
    )
    parser.add_argument("identifier", help="ticker (e.g. AAPL) or CIK (e.g. 0000320193)")
    parser.add_argument(
        "--limit",
        type=int,
        default=1,
        help="how many recent Form 4 filings to parse (default 1; more = more requests)",
    )
    args = parser.parse_args(argv)

    if _user_agent() == DEFAULT_USER_AGENT:
        print(
            "Note: using the placeholder User-Agent. Set EDGAR_USER_AGENT to "
            "your own contact (e.g. 'my-app/1.0 (contact: you@example.com)') "
            "before regular use — the SEC requires it.",
            file=sys.stderr,
        )

    try:
        transactions = get_form4_transactions(args.identifier, limit=args.limit)
    except EdgarError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if not transactions:
        print(
            f"No parseable Form 4 transactions found for {args.identifier!r}.",
            file=sys.stderr,
        )
        return 1

    first = transactions[0]
    print(f"{first['issuer_name'] or ''} ({first['issuer_symbol'] or ''}) — Form 4")
    print(format_table(transactions))
    print(f"\n{len(transactions)} transaction(s) from {len({t['accession_number'] for t in transactions})} filing(s).")
    print("Source: SEC EDGAR (public filings). Educational only — not financial advice.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
