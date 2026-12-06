"""Offline tests for the Form 4 parser.

All tests parse the hand-written sample XML in data/sample_form4.xml —
no network calls anywhere in this file.
"""

from pathlib import Path

import pytest

import form4

SAMPLE_XML = (Path(__file__).resolve().parent.parent / "data" / "sample_form4.xml").read_text()


@pytest.fixture(scope="module")
def parsed():
    return form4.parse_form4_xml(SAMPLE_XML)


def test_issuer_fields(parsed):
    assert parsed["issuer_name"] == "EXAMPLE WIDGETS INC"
    assert parsed["issuer_symbol"] == "EXW"
    assert parsed["issuer_cik"] == "0001234567"


def test_owner_name_title_and_roles(parsed):
    assert parsed["owner_name"] == "EXAMPLE JANE"
    assert parsed["owner_title"] == "Chief Technology Officer"
    assert parsed["owner_roles"] == ["Officer"]


def test_transaction_count(parsed):
    assert len(parsed["transactions"]) == 3


def test_buy_transaction_fields(parsed):
    buy = parsed["transactions"][0]
    assert buy["transaction_code"] == "P"
    assert buy["code_meaning"] == "open-market purchase"
    assert buy["transaction_date"] == "2026-11-10"
    assert buy["security_title"] == "Common Stock"
    assert buy["shares"] == 500
    assert buy["price_per_share"] == pytest.approx(42.10)
    assert buy["shares_owned_after"] == 12500
    assert buy["acquired_or_disposed"] == "A"


def test_buy_value_is_shares_times_price(parsed):
    buy = parsed["transactions"][0]
    assert buy["value"] == pytest.approx(500 * 42.10)


def test_grant_without_price_has_no_value(parsed):
    # A grant/award (code A) carries no price — the parser must not invent one.
    grant = parsed["transactions"][1]
    assert grant["transaction_code"] == "A"
    assert grant["shares"] == 100
    assert grant["price_per_share"] is None
    assert grant["value"] is None


def test_sell_transaction_fields(parsed):
    sell = parsed["transactions"][2]
    assert sell["transaction_code"] == "S"
    assert sell["code_meaning"] == "open-market sale"
    assert sell["transaction_date"] == "2026-11-13"
    assert sell["shares"] == 200
    assert sell["price_per_share"] == pytest.approx(45.75)
    assert sell["value"] == pytest.approx(200 * 45.75)
    assert sell["shares_owned_after"] == 12400
    assert sell["acquired_or_disposed"] == "D"


def test_table_contains_key_values(parsed):
    table = form4.format_table(parsed["transactions"])
    assert "EXAMPLE JANE" in table
    assert "2026-11-10" in table
    assert "$21,050.00" in table  # 500 x 42.10
    assert "$9,150.00" in table  # 200 x 45.75
    assert "—" in table  # the grant row has no price/value


def test_empty_non_derivative_table_yields_no_transactions():
    xml = """<ownershipDocument>
      <issuer><issuerName>NO TRADES INC</issuerName></issuer>
      <reportingOwner><reportingOwnerId>
        <rptOwnerName>DOE JOHN</rptOwnerName>
      </reportingOwnerId></reportingOwner>
      <nonDerivativeTable/>
    </ownershipDocument>"""
    assert form4.parse_form4_xml(xml)["transactions"] == []


def test_unparseable_xml_raises():
    with pytest.raises(ValueError):
        form4.parse_form4_xml("<ownershipDocument><unclosed>")


def test_extract_embedded_xml_returns_block():
    txt = "header junk\n<XML>\n<ownershipDocument><issuer><issuerName>X</issuerName></issuer></ownershipDocument>\n</XML>\ntrailer"
    block = form4.extract_embedded_xml(txt)
    assert block is not None
    assert block.startswith("<ownershipDocument>")
    assert form4.parse_form4_xml(block)["issuer_name"] == "X"


def test_extract_embedded_xml_returns_none_when_absent():
    assert form4.extract_embedded_xml("<html>no xml block here</html>") is None
