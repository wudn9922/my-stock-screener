import datetime as dt
import unittest

from scripts import build_conservative_pe as pe


NAMES = [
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
]
HEADLINES = [
    ("JP Morgan Chase", "JPM", "JPMorgan Chase profit falls", True),
    ("Caseys General Stores", "CASY", "Casey's General Stores cuts outlook", True),
    ("Costco Wholesale", "COST", "Costco (NASDAQ:COST) sales slow", True),
    ("Costco Wholesale", "COST", "Costco (COST) sales slow", True),
    ("Costco Wholesale", "COST", "Retailers face higher cost", False),
    ("Gartner", "IT", "Rival information technology (IT) spending slows", False),
    ("Gartner", "IT", "Consultant (NYSE: IT) cuts outlook", True),
    ("Eaton", "ETN", "Eatonville sales rise", False),
    ("NICE", "NICE", "Nice number: profit rises", False),
    ("NICE", "NICE", "NICE cuts outlook", True),
]


class NewsNames(unittest.TestCase):
    def test_share_type_and_legal_form_leave_the_news_name(self):
        for listed, shown, searched in NAMES:
            with self.subTest(listed):
                self.assertEqual(pe.issuer_name(listed), shown)
                self.assertEqual(pe.news_term(listed), searched)

    def test_headline_must_name_the_company_or_its_listed_ticker(self):
        for alias, ticker, title, named in HEADLINES:
            with self.subTest(title):
                self.assertIs(pe.names_company(alias, ticker, title), named)

    def test_known_quote_templates_take_priority_over_event_keywords(self):
        for alias, ticker, title in (
                ("Costco", "COST", "Costco (COST) Stock Price, News, Quote & Earnings"),
                ("Westamerica Bancorporation", "WABC", "Westamerica Bancorporation (WABC) Stock Price, News & Analysis"),
                ("Woodward", "WWD", "Woodward (WWD) Stock Price Today, Quote, Latest News and Earnings"),
                ("台達電", "2308", "【10:05 即時新聞】台達電(2308)股價上漲3.2%，AI伺服器電源營收創高"),
                ("台達電", "2308", "台達電 2308 即時報價 財報")):
            with self.subTest(title=title):
                self.assertTrue(pe.quote_page(title, "", alias, ticker))

    def test_quote_only_titles_leave_event_words_and_numbers_alone(self):
        for title, quote in (("MGE Energy Inc Stock, MGEE", True), ("MGEE Stock Price Quote - Example", True),
                             ("MGE Energy Stock Falls After Rate Case Ruling", False),
                             ("MGE Energy Reports Third-Quarter Earnings", False), ("MGEE Stock Price $45", False)):
            self.assertEqual(pe.quote_page(title, "Example", "MGE Energy", "MGEE"), quote)
        self.assertTrue(pe.quote_page("測試(2480)股價走勢", "", "測試", "2480"))

    def test_garmin_headline_is_kept(self):
        row = pe.headline_row("https://news.google.com/rss/articles/a", "Garmin cuts guidance as fitness sales slow",
                              "Example", "Mon, 21 Dec 2026 12:00:00 GMT", False,
                              pe.news_term("Garmin Ltd. Common Stock (Switzerland)"), "GRMN", dt.date(2026, 12, 22), 30)
        self.assertEqual(row["title"], "Garmin cuts guidance as fitness sales slow")


if __name__ == "__main__":
    unittest.main()
