import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import paths
import workflows
RealThrottle = workflows.Throttle


async def _no_repair(*_args):
    return False

from web_to_epub import (
    CHAPTER_FETCH_ATTEMPTS,
    RateLimited,
    is_rate_limit_page,
    open_page,
    clean_chapter_html,
    content_minimum,
    fetch_chapter,
    validate_content_text,
    with_heading,
)


class FakePage:
    def __init__(self, html):
        self.html = html
        self.goto_calls = 0

    async def goto(self, *_args, **_kwargs):
        self.goto_calls += 1

    async def wait_for_load_state(self, *_args, **_kwargs):
        pass

    async def content(self):
        return self.html

    async def evaluate(self, *_args):
        return None

    async def wait_for_timeout(self, _milliseconds):
        pass

    async def bring_to_front(self):
        pass


class ContentValidationTests(unittest.TestCase):
    def test_bootstrap_minimum_is_500_characters(self):
        self.assertFalse(validate_content_text("x" * 499, [])[0])
        self.assertTrue(validate_content_text("x" * 500, [])[0])

    def test_adaptive_minimum_is_quarter_of_rolling_median(self):
        lengths = [1000, 2000]
        self.assertEqual(content_minimum(lengths), 375)
        self.assertFalse(validate_content_text("x" * 374, lengths)[0])
        self.assertTrue(validate_content_text("x" * 375, lengths)[0])

    def test_loading_placeholder_is_rejected_even_when_long(self):
        text = "Waiting for content to load " + ("x" * 1000)
        valid, reason, *_ = validate_content_text(text, [])
        self.assertFalse(valid)
        self.assertEqual(reason, "loading placeholder detected")


class FetchChapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_retries_until_page_content_is_valid(self):
        page = FakePage("<html><body><div id='content'>" + ("x" * 600) + "</div></body></html>")
        validated_lengths = []
        readiness_results = [
            (False, "loading placeholder detected", 30, 500),
            (True, "", 600, 500),
        ]

        with patch("web_to_epub.wait_for_valid_content", side_effect=readiness_results):
            result, failure = await fetch_chapter(page, "https://example.com/c1", "#content", validated_lengths, max_attempts=3)

        self.assertIsNone(failure)
        self.assertEqual(result["chars"], 600)
        self.assertIn("x" * 600, result["html"])
        self.assertEqual(page.goto_calls, 2)
        self.assertEqual(validated_lengths, [600])

    async def test_persistent_loading_content_fails_after_all_attempts(self):
        page = FakePage("<html><body><div id='content'>Waiting for content to load</div></body></html>")
        failed_readiness = (False, "loading placeholder detected", 31, 500)

        with patch("web_to_epub.wait_for_valid_content", return_value=failed_readiness):
            result, failure = await fetch_chapter(page, "https://example.com/c2", "#content", [])

        self.assertIsNone(result)
        self.assertEqual(page.goto_calls, CHAPTER_FETCH_ATTEMPTS)
        self.assertEqual(failure["attempts"], CHAPTER_FETCH_ATTEMPTS)
        self.assertEqual(failure["reason"], "loading placeholder detected")
        self.assertIn("Waiting for content to load", failure["html"])

    async def test_single_attempt_reports_without_retrying(self):
        page = FakePage("<html><body><div id='content'>short</div></body></html>")
        failed_readiness = (False, "content shorter than required minimum", 5, 500)

        with patch("web_to_epub.wait_for_valid_content", return_value=failed_readiness):
            result, failure = await fetch_chapter(page, "https://example.com/c3", "#content", [], max_attempts=1)

        self.assertIsNone(result)
        self.assertEqual(page.goto_calls, 1)
        self.assertEqual(failure["character_count"], 5)


class FakeResponse:
    def __init__(self, status, headers=None):
        self.status = status
        self._headers = headers or {}

    async def all_headers(self):
        return self._headers


class RateLimitTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_429_raises_with_the_retry_after_hint(self):
        page = FakePage("<html><body>slow down</body></html>")

        async def goto(*_args, **_kwargs):
            return FakeResponse(429, {"retry-after": "42"})

        page.goto = goto
        with self.assertRaises(RateLimited) as caught:
            await open_page(page, "https://example.com/c1")
        self.assertEqual(caught.exception.retry_after, 42)

    async def test_too_many_requests_page_raises(self):
        page = FakePage("<html><body><h1>Too Many Requests</h1></body></html>")
        with self.assertRaises(RateLimited):
            await open_page(page, "https://example.com/c1")

    def test_a_long_chapter_mentioning_rate_limits_is_not_an_error_page(self):
        self.assertFalse(is_rate_limit_page("<p>" + "She said too many requests. " + "word " * 600 + "</p>"))

    async def test_backoff_waits_then_succeeds_and_slows_the_pace(self):
        throttle = workflows.Throttle(interval=0)
        task = workflows.Task("download")
        calls = {"n": 0}

        async def flaky():
            calls["n"] += 1
            if calls["n"] == 1:
                raise RateLimited(retry_after=0.05)
            return "ok"

        with patch.object(throttle, "limited", return_value=0.0):
            self.assertEqual(await workflows.with_backoff(task, throttle, flaky), "ok")
        self.assertEqual(calls["n"], 2)
        self.assertIn("limitando", task.message)

    async def test_gives_up_after_repeated_rate_limits(self):
        throttle = workflows.Throttle(interval=0)
        task = workflows.Task("download")

        async def always_limited():
            raise RateLimited()

        with patch.object(throttle, "limited", return_value=0.0):
            with self.assertRaises(RateLimited):
                await workflows.with_backoff(task, throttle, always_limited, attempts=3)

    def test_throttle_doubles_the_interval_and_recovers(self):
        throttle = workflows.Throttle(interval=1.5)
        self.assertEqual(throttle.limited(), 10.0)
        self.assertEqual(throttle.interval, 3.0)
        self.assertEqual(throttle.limited(retry_after=90), 90)
        for _ in range(15):
            throttle.succeeded()
        self.assertLess(throttle.interval, 6.0)


class DownloadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.jobs_folder = tempfile.TemporaryDirectory()
        patcher = patch.object(paths, "JOBS_DIR", Path(self.jobs_folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.jobs_folder.cleanup)

    def make_job(self, folder, count=30):
        return {
            "id": "job1",
            "chapters": [{"title": f"Chapter {n}", "url": f"https://x.test/{n}"} for n in range(count)],
            "content_selector": "#c",
            "book": {"title": "Book", "author": "", "language": "en"},
            "results": {},
            "failures": {},
            "output": str(Path(folder) / "book.epub"),
        }

    async def run_download(self, job, behaviour):
        class FakePageHandle:
            async def close(self):
                pass

        async def fake_new_page(*_args, **_kwargs):
            return FakePageHandle()

        async def fake_fetch(_page, url, *_args, **_kwargs):
            return behaviour(int(url.rsplit("/", 1)[1]))

        task = workflows.Task("download")
        with patch.object(workflows, "new_page", fake_new_page), patch.object(workflows, "fetch_chapter", fake_fetch), \
                patch.object(workflows, "repair_selector", _no_repair), \
                patch.object(workflows, "Throttle", lambda *_: RealThrottle(interval=0)), \
                patch.object(RealThrottle, "limited", return_value=0.0):
            return await workflows.download(None, task, job, list(range(len(job["chapters"]))))

    async def test_text_failures_in_a_row_stop_the_run_but_keep_the_epub(self):
        def behaviour(n):
            if n < 5:
                return {"html": f"<p>text {n}</p>", "chars": 900}, None
            return None, {"reason": "content shorter than required minimum", "character_count": 3, "html": ""}

        with tempfile.TemporaryDirectory() as folder:
            job = self.make_job(folder)
            summary = await self.run_download(job, behaviour)
            self.assertTrue(Path(job["output"]).exists())

        self.assertEqual(summary["saved"], 5)
        self.assertEqual(summary["missing"], 25)
        self.assertIn("otra plantilla", summary["stopped"])
        self.assertEqual(workflows.missing_chapters(job)[0], 5)

    async def test_rate_limit_stops_the_run_with_a_partial_epub(self):
        def behaviour(n):
            if n < 4:
                return {"html": f"<p>text {n}</p>", "chars": 900}, None
            raise RateLimited()

        with tempfile.TemporaryDirectory() as folder:
            job = self.make_job(folder)
            summary = await self.run_download(job, behaviour)
            self.assertTrue(Path(job["output"]).exists())

        self.assertEqual(summary["saved"], 4)
        self.assertIn("limitando", summary["stopped"])

    async def test_continuing_only_fetches_what_is_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            job = self.make_job(folder, count=4)
            job["results"] = {0: {"html": "<p>a</p>", "chars": 900}, 2: {"html": "<p>c</p>", "chars": 900}}
            fetched = []

            def behaviour(n):
                fetched.append(n)
                return {"html": f"<p>{n}</p>", "chars": 900}, None

            task = workflows.Task("download")
            class P:
                async def close(self): pass
            async def fake_new_page(*_a, **_k): return P()
            async def fake_fetch(_p, url, *_a, **_k): return behaviour(int(url.rsplit("/", 1)[1]))
            with patch.object(workflows, "new_page", fake_new_page), patch.object(workflows, "fetch_chapter", fake_fetch), \
                    patch.object(workflows, "repair_selector", _no_repair), \
                    patch.object(workflows, "Throttle", lambda *_: RealThrottle(interval=0)):
                summary = await workflows.download(None, task, job, workflows.missing_chapters(job))

        self.assertEqual(sorted(fetched), [1, 3])
        self.assertEqual((summary["saved"], summary["missing"], summary["stopped"]), (4, 0, ""))


class ChapterHtmlTests(unittest.TestCase):
    def test_clean_removes_scripts_styles_and_attributes(self):
        html = "<div id='a' class='b' style='x'><script>alert(1)</script><p onclick='x()'>Hello</p><p> </p><iframe src='x'></iframe></div>"
        cleaned = clean_chapter_html(html)
        self.assertEqual(cleaned, "<div><p>Hello</p></div>")

    def test_heading_added_unless_text_already_starts_with_title(self):
        self.assertTrue(with_heading("Chapter 1", "<p>Once upon a time</p>").startswith("<h2>Chapter 1</h2>"))
        existing = "<h3>Chapter 1: Start</h3><p>Once upon a time</p>"
        self.assertEqual(with_heading("Chapter 1", existing), existing)


if __name__ == "__main__":
    unittest.main()
