import datetime as dt

import pytest

from scripts import build_conservative_pe as pe


@pytest.mark.parametrize(("listed", "shown", "searched"), [
    ("Garmin Ltd. Common Stock (Switzerland)", "Garmin Ltd.", "Garmin"),
    ("Accenture plc Class A Ordinary Shares (Ireland)", "Accenture plc", "Accenture"),
    ("UnitedHealth Group Incorporated Common Stock (DE)", "UnitedHealth Group Incorporated", "UnitedHealth Group"),
    ("Lennar Corporation Class B", "Lennar Corporation", "Lennar"),
    ("TJX Companies, Inc. (The)", "TJX Companies, Inc.", "TJX"),
    ("Procter & Gamble Company (The)", "Procter & Gamble Company", "Procter & Gamble"),
    ("Arthur J. Gallagher & Co.", "Arthur J. Gallagher & Co.", "Arthur J. Gallagher"),
    ("The Travelers Companies, Inc.", "The Travelers Companies, Inc.", "Travelers"),
    ("The Bancorp, Inc.", "The Bancorp, Inc.", "The Bancorp"),
    ("Eaton Corporation, PLC", "Eaton Corporation, PLC", "Eaton"),
    ("Vista Energy S.A.B. de C.V.", "Vista Energy S.A.B. de C.V.", "Vista Energy"),
    ("UVSP Class Common", "UVSP Class Common", "UVSP Class Common"),
])
def test_share_type_and_legal_form_leave_the_news_name(listed, shown, searched):
    assert pe.issuer_name(listed) == shown
    assert pe.news_term(listed) == searched


@pytest.mark.parametrize(("alias", "ticker", "title", "named"), [
    ("JP Morgan Chase", "JPM", "JPMorgan Chase profit falls", True),
    ("Caseys General Stores", "CASY", "Casey's General Stores cuts outlook", True),
    ("Costco Wholesale", "COST", "Costco (NASDAQ:COST) sales slow", True),
    ("Costco Wholesale", "COST", "Costco (COST) sales slow", True),
    ("Costco Wholesale", "COST", "Retailers face higher cost", False),
    ("Gartner", "IT", "Rival information technology (IT) spending slows", False),
    ("Gartner", "IT", "Consultant (NYSE: IT) cuts outlook", True),
    ("Eaton", "ETN", "Eatonville sales rise", False),
])
def test_headline_must_name_the_company_or_its_listed_ticker(alias, ticker, title, named):
    assert pe.names_company(alias, ticker, title) is named


def test_garmin_headline_is_kept():
    row = pe.headline_row("https://news.google.com/rss/articles/a", "Garmin cuts guidance as fitness sales slow", "Example",
                          "Mon, 21 Dec 2026 12:00:00 GMT", False,
                          pe.news_term("Garmin Ltd. Common Stock (Switzerland)"), "GRMN", dt.date(2026, 12, 22), 30)
    assert row["title"] == "Garmin cuts guidance as fitness sales slow"
