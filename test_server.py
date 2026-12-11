import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from ebooklib import epub

import server
from web_to_epub import build_page_url, create_epub


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.client = server.app.test_client()

    def post(self, path, payload):
        return self.client.post(path, json=payload, headers={"Host": "127.0.0.1:8642"})

    def test_refuses_requests_addressed_to_other_hosts(self):
        response = self.client.get("/", headers={"Host": "evil.example"})
        self.assertEqual(response.status_code, 403)

    def test_serves_the_page_locally(self):
        response = self.client.get("/", headers={"Host": "localhost:8642"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("EPUBGenerator", response.get_data(as_text=True))
        response.close()

    def test_analyze_rejects_addresses_that_are_not_web_pages(self):
        for bad in ("", "file:///etc/passwd", "javascript:alert(1)", "ftp://host/x"):
            response = self.post("/api/analyze", {"url": bad})
            self.assertEqual(response.status_code, 400, bad)

    def test_normalize_url_adds_https(self):
        self.assertEqual(server.normalize_url("example.com/novel"), "https://example.com/novel")
        self.assertEqual(server.normalize_url("http://localhost:8000/x"), "http://localhost:8000/x")

    def test_download_needs_chapters_with_web_addresses(self):
        bad = {"chapters": [{"title": "A", "url": "file:///etc/passwd"}], "content_selector": "#c"}
        self.assertEqual(self.post("/api/download", bad).status_code, 400)
        self.assertEqual(self.post("/api/download", {"chapters": [], "content_selector": "#c"}).status_code, 400)

    def test_check_reports_numbering_problems(self):
        chapters = [{"title": f"Chapter {n}", "url": f"https://x.test/{n}"} for n in (1, 2, 4)]
        data = self.post("/api/check", {"chapters": chapters}).get_json()
        self.assertEqual(data["summary"]["gaps"], 1)
        self.assertEqual(data["chapters"][2]["warnings"], ["Salta del 2 al 4"])

    def test_only_one_task_runs_at_a_time(self):
        running = server.workflows.Task("analyze")
        with patch.dict(server.tasks, {running.id: running}):
            response = self.post("/api/analyze", {"url": "https://example.com/n"})
        self.assertEqual(response.status_code, 409)

    def test_safe_filename_removes_path_characters(self):
        self.assertEqual(server.safe_filename('A/B:C*"D"?'), "ABCD")
        self.assertEqual(server.safe_filename("..."), "novela")

    def test_remember_site_saves_selectors_for_the_host(self):
        job = {
            "content_selector": "#reader",
            "site": {"host": "novels.example", "chapter_list_selector": "#chapters a", "pagination_pattern": "page={n}"},
        }
        with tempfile.TemporaryDirectory() as folder, patch.object(server.paths, "USER_SITES_FILE", Path(folder) / "sites.json"):
            server.remember_site(job)
            saved = json.loads((Path(folder) / "sites.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["novels.example"]["content_selector"], "#reader")
        self.assertEqual(saved["novels.example"]["pagination_pattern"], "page={n}")


class EpubTests(unittest.TestCase):
    def test_chapters_keep_their_order_titles_and_metadata(self):
        chapters = [("The Boy", "<p>One</p>"), ("A Stranger", "<p>Two</p>"), ("Old Debts", "<p>Three</p>")]
        with tempfile.TemporaryDirectory() as folder:
            target = str(Path(folder) / "book.epub")
            create_epub("The Long Road", "Ana Pérez", "es", chapters, target)

            with zipfile.ZipFile(target) as archive:
                self.assertEqual(archive.read("mimetype"), b"application/epub+zip")
            book = epub.read_epub(target)

        self.assertEqual(book.get_metadata("DC", "title")[0][0], "The Long Road")
        self.assertEqual(book.get_metadata("DC", "creator")[0][0], "Ana Pérez")
        self.assertEqual([item.title for item in book.toc], ["The Boy", "A Stranger", "Old Debts"])
        spine_files = [book.get_item_with_id(ref).get_name() for ref, _ in book.spine if ref != "nav"]
        self.assertEqual(spine_files, ["chapter_00001.xhtml", "chapter_00002.xhtml", "chapter_00003.xhtml"])


class PageUrlTests(unittest.TestCase):
    def test_query_pattern_from_a_url_without_it(self):
        self.assertEqual(build_page_url("https://x.test/novel", "page={n}", 3), "https://x.test/novel?page=3")

    def test_query_pattern_replaces_an_existing_value(self):
        self.assertEqual(build_page_url("https://x.test/novel?page=9", "page={n}", 2), "https://x.test/novel?page=2")

    def test_path_pattern_from_any_list_page(self):
        self.assertEqual(build_page_url("https://x.test/novel/trang-5/", "trang-{n}", 1), "https://x.test/novel/")
        self.assertEqual(build_page_url("https://x.test/novel/trang-5/", "trang-{n}", 4), "https://x.test/novel/trang-4/")

    def test_no_pattern_returns_the_same_url(self):
        self.assertEqual(build_page_url("https://x.test/novel", "", 2), "https://x.test/novel")


if __name__ == "__main__":
    unittest.main()
