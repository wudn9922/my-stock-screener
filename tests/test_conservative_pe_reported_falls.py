import unittest

from scripts import build_conservative_pe as m
from tests.test_conservative_pe_ai import NEWS, PUBLIC


def release(text, date="2026-10-22"):
    return dict(url=f"https://www.sec.gov/{date}", date=date, title="Test Inc. earnings press release (SEC Form 8-K, Exhibit 99.1)",
                excerpt=text)


class ReportedFallsTests(unittest.TestCase):
    def test_a_shrinking_business_is_listed_and_smaller_costs_are_not(self):
        rows = [release("Third Quarter 2026\n•Net premiums written decreased 7% from the third quarter of 2025;\n"
                        "•Noninterest expense decreased 3%\n•Book value per share was $55.02, down 5% from last quarter\n"
                        "•Total revenue increased 12%\n•Average deposits declined 1% sequentially"),
                release("•Net premiums written decreased 5% from the second quarter of 2025;", "2026-07-23")]
        self.assertEqual(m.reported_falls(rows), [
            "2026-10-22: Net premiums written decreased 7% from the third quarter of 2025",
            "2026-10-22: Average deposits declined 1% sequentially"])

    def test_news_articles_are_not_company_statements(self):
        self.assertEqual(m.reported_falls([dict(NEWS[0], excerpt="Sales fell 9%.")]), [])

    def test_prompt_explains_the_list_only_when_there_is_one(self):
        self.assertNotIn("reportedFalls", m.build_prompt(PUBLIC, NEWS, None)[0])
        prompt = m.build_prompt(PUBLIC, [release("Net sales fell 9% in the quarter.")], None)[0]
        self.assertIn("company.reportedFalls are lines", prompt)
        self.assertIn('"reportedFalls":["2026-10-22: Net sales fell 9% in the quarter"]', prompt)


if __name__ == "__main__":
    unittest.main()
