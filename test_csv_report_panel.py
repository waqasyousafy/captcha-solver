import csv
import tempfile
import unittest
from pathlib import Path
from typing import Dict, Optional

from csv_report_panel import classify_status, filter_contactus_rows, read_csv, summarize_rows
from test import _review_urls
from url_review import review_url


class CsvReportPanelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rows: list[Dict[str, Optional[str]]] = [
            {"url": "https://example.test/contact-us", "status": "SUCCESS"},
            {"url": "https://example.test/contact_us", "status": "failed"},
            {"url": "https://example.test/about", "status": "success"},
            {"url": "https://example.test/contactus", "status": ""},
        ]

    def test_filters_contactus_pages_case_insensitively(self) -> None:
        matches = filter_contactus_rows(self.rows, "url")
        self.assertEqual(len(matches), 3)

    def test_summarizes_existing_status_values(self) -> None:
        matches, successful, failed, other = summarize_rows(self.rows, "url", "status")
        self.assertEqual((len(matches), successful, failed, other), (3, 1, 1, 1))

    def test_unknown_status_is_not_counted_as_success_or_failure(self) -> None:
        self.assertEqual(classify_status("in progress"), "other")
        self.assertEqual(classify_status(None), "other")

    def test_reviews_urls_sequentially_and_skips_captcha_pages(self) -> None:
        class FakeDriver:
            html = ""

            def __init__(self) -> None:
                self.visited = []

            def get(self, url: str) -> None:
                self.visited.append(url)
                self.html = "recaptcha" if len(self.visited) == 1 else "<html></html>"

        driver = FakeDriver()
        reviewed = _review_urls(
            driver,
            [
                {"url": "https://example.test/contact-us", "status": ""},
                {"url": "https://example.test/contactus", "status": ""},
            ],
            "url",
        )

        self.assertEqual(len(driver.visited), 2)
        self.assertEqual(
            [row["review_status"] for row in reviewed],
            ["captcha_skipped", "success"],
        )

    def test_review_url_reports_elapsed_time_and_classifies_captcha(self) -> None:
        class FakeDriver:
            html = '<iframe src="recaptcha"></iframe>'

            def get(self, url: str) -> None:
                self.url = url

        status, detail, duration = review_url(FakeDriver(), "https://example.test/contactus")
        self.assertEqual(status, "captcha_skipped")
        self.assertIn("no interaction", detail)
        self.assertGreaterEqual(duration, 0)

    def test_reads_utf8_bom_csv(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pages.csv"
            with path.open("w", encoding="utf-8-sig", newline="") as csv_file:
                writer = csv.DictWriter(csv_file, fieldnames=["url", "status"])
                writer.writeheader()
                writer.writerow({"url": "https://example.test/contactus", "status": "success"})

            headers, rows = read_csv(path)

        self.assertEqual(headers, ["url", "status"])
        self.assertEqual(len(rows), 1)

    def test_summarizes_header_only_csv_as_zero_rows(self) -> None:
        matches, successful, failed, other = summarize_rows([], "url", "status")
        self.assertEqual((matches, successful, failed, other), ([], 0, 0, 0))


if __name__ == "__main__":
    unittest.main()
