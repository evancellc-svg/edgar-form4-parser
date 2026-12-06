# EDGAR Form 4 Parser

A thin, small parser for SEC EDGAR Form 4 filings — the public disclosures
company insiders (officers, directors, 10% owners) file when they buy or
sell their company's stock. It fetches a company's recent Form 4 filings,
parses the XML, and prints a readable summary. That is all it does.

This is a portfolio demo, written clean-room for that purpose. It is not a
product, not a signal, and not investment advice. Insider filings are
public disclosures, not buy/sell signals.

## Quickstart

Prereqs: Python 3.10+.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Set your own User-Agent contact — the SEC requires one.
export EDGAR_USER_AGENT="edgar-form4-parser/0.1 (contact: you@example.com)"

python -m form4 AAPL            # by ticker
python -m form4 0000320193      # by CIK (10 digits, zero-padded)
python -m form4 AAPL --limit 3  # up to 3 recent Form 4 filings
```

Sample run (real output, live EDGAR, Nov 21, 2026):

```text
$ python -m form4 AAPL
Apple Inc. (AAPL) — Form 4
DATE        INSIDER               CODE        SHARES     PRICE         VALUE  OWNED AFTER
-----------------------------------------------------------------------------------------
2026-11-17  Newstead Jennifer     S            2,398   $352.77   $845,942.46       25,200

1 transaction(s) from 1 filing(s).
Source: SEC EDGAR (public filings). Educational only — not financial advice.
```

The offline sample XML renders the same way (fictional data):

```text
DATE        INSIDER               CODE        SHARES     PRICE         VALUE  OWNED AFTER
-----------------------------------------------------------------------------------------
2026-11-10  EXAMPLE JANE          P              500    $42.10    $21,050.00       12,500
2026-11-12  EXAMPLE JANE          A              100         —             —       12,600
2026-11-13  EXAMPLE JANE          S              200    $45.75     $9,150.00       12,400
```

## How it works

- **Fetch:** the EDGAR submissions index
  (`data.sec.gov/submissions/CIK##########.json`) lists a company's recent
  filings; Form 4 entries are filtered out and each filing's ownership XML
  is fetched from `sec.gov/Archives/edgar/data/...`. A ticker is
  resolved to a CIK through `sec.gov/files/company_tickers.json` (one extra
  request). One real-world wrinkle, handled in `fetch_filing_xml`: the
  submissions index often lists the XSL-rendered display copy
  (`xslF345X06/form4.xml`), which is HTML, not raw XML — so the fetcher
  falls back to the raw `.xml` file listed in the filing's `index.json`,
  and to an embedded `<XML>` block for older `.txt` submissions.
- **Parse:** `xml.etree.ElementTree` (stdlib) reads the non-derivative
  transactions: date, security title, transaction code (`P` = open-market
  purchase, `S` = open-market sale, `A` = grant/award, `M` = exercise,
  `G` = gift), shares, price per share, shares owned after, and the
  reporting owner's name, title, and role. Value is shares × price, and
  only when both are known — a grant with no price gets no value, never
  an invented one.
- **Honest failures:** if EDGAR is unreachable, or a company has no recent
  Form 4 filings, or none of them contain parseable transactions, the CLI
  prints a clear message and exits non-zero. It never fabricates a
  transaction.

## SEC fair-access notes

EDGAR is free and public, but the SEC asks users to follow its fair-access
rules (https://www.sec.gov/os/webmaster-faq):

- **User-Agent required.** Every request sends a descriptive User-Agent
  with a contact address. The default in `form4.py` is a placeholder
  (`example@example.com`) — set `EDGAR_USER_AGENT` to your own before
  regular use.
- **Rate limit: 10 requests/second.** A default run makes 2 requests
  (submissions index + one filing XML); a ticker lookup adds 1. The code
  also pauses briefly between requests. Keep `--limit` small.

## Files

| File | Purpose |
| --- | --- |
| `form4.py` | Fetch, parse, CLI, and table formatting. |
| `data/sample_form4.xml` | Hand-written fictional Form 4 (fictional company and insider) so the parser and tests work offline. |
| `tests/test_form4.py` | Offline pytest suite: issuer/owner fields, buy/sell/grant transactions, value math, missing-price handling, empty and malformed XML. |

## What this demo deliberately does NOT contain

- No clustering, no insider-signal scoring, no recommendations. This is a
  parser, not an analytics engine.
- No API keys, no `.env`, no paid data. EDGAR is public and free.
- No real data in the repo. The sample XML is fictional; live runs fetch
  from EDGAR on demand.

## Disclaimer

Educational only — not financial advice. Insider filings are public
disclosures, not buy/sell signals. A Form 4 shows what an insider did,
not what a stock will do.

## Verified

- [x] `pytest` passes offline (no network in tests): 12/12.
- [x] Live EDGAR fetch, Nov 21, 2026: `python -m form4 AAPL` and
      `python -m form4 0000320193` both returned the same real filing —
      Apple Inc., 2026-11-17, Jennifer Newstead, S, 2,398 shares @
      $352.77 ($845,942.46), 25,200 owned after. The fetcher's XSL/`.txt`
      fallbacks were found and fixed during this check (see "How it works").

## License

MIT — see `LICENSE`.
