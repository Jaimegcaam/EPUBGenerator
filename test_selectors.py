import asyncio
import unittest
from unittest.mock import patch

import workflows

RealThrottle = workflows.Throttle

STORY = "<p>" + "Una frase de relleno bastante larga para superar el minimo. " * 15 + "</p>"
NEW_TEMPLATE = f"<html><body><div id='chapter-content'>{STORY}</div><div class='text-left'>{STORY}</div></body></html>"
OLD_TEMPLATE = f"<html><body><div class='text-left'>{STORY}</div></body></html>"
CHAPTERS = [{"title": f"C{n}", "url": f"https://x.test/c/{n}"} for n in range(10)]


class ChooseSelectorTests(unittest.TestCase):
    def choose(self, pages: dict, known):
        async def fake_load(page, task, url):
            return pages[url]

        async def run():
            with patch.object(workflows, "load", fake_load):
                return await workflows.choose_text_selector(None, workflows.Task("analyze"), workflows.Throttle(0), CHAPTERS, known)

        return asyncio.run(run())

    def test_the_selector_must_work_on_the_old_chapters_too(self):
        # the newest chapter has an extra wrapper; the others do not
        pages = {c["url"]: OLD_TEMPLATE for c in CHAPTERS}
        pages[CHAPTERS[0]["url"]] = NEW_TEMPLATE
        selector, sample, consistent = self.choose(pages, ["#chapter-content", "div.text-left"])
        self.assertEqual(selector, "div.text-left")
        self.assertTrue(consistent)
        self.assertTrue(sample["ok"])

    def test_it_says_when_no_single_selector_works_in_every_sample(self):
        pages = {c["url"]: f"<html><body><div id='x{n}'>{STORY}</div></body></html>" for n, c in enumerate(CHAPTERS)}
        _selector, _sample, consistent = self.choose(pages, ["#x0"])
        self.assertFalse(consistent)

    def test_samples_are_first_middle_and_last(self):
        asked = []

        async def fake_load(page, task, url):
            asked.append(url)
            return OLD_TEMPLATE

        async def run():
            with patch.object(workflows, "load", fake_load):
                await workflows.choose_text_selector(None, workflows.Task("analyze"), workflows.Throttle(0), CHAPTERS, ["div.text-left"])

        asyncio.run(run())
        self.assertEqual(asked, ["https://x.test/c/0", "https://x.test/c/5", "https://x.test/c/9"])


if __name__ == "__main__":
    unittest.main()


class RepairTests(unittest.TestCase):
    def test_a_wrong_saved_selector_is_replaced_before_downloading(self):
        import tempfile
        from pathlib import Path

        import paths

        job = {"id": "j1", "chapters": CHAPTERS, "results": {}, "failures": {}, "content_selector": "#chapter-content",
               "book": {"title": "T"}, "finished": False}
        pages = {c["url"]: OLD_TEMPLATE for c in CHAPTERS}

        class FakePage:
            async def close(self):
                pass

        async def fake_new_page(context, block_assets=False):
            return FakePage()

        async def fake_load(page, task, url, selector=""):
            return pages[url]

        async def run():
            with tempfile.TemporaryDirectory() as folder, patch.object(paths, "JOBS_DIR", Path(folder)), \
                    patch.object(workflows, "new_page", fake_new_page), patch.object(workflows, "load", fake_load), \
                    patch.object(workflows, "Throttle", lambda *_: RealThrottle(0)):
                changed = await workflows.repair_selector(None, workflows.Task("download"), job)
                again = await workflows.repair_selector(None, workflows.Task("download"), job)
                return changed, again

        changed, again = asyncio.run(run())
        self.assertTrue(changed)
        self.assertEqual(job["content_selector"], "div.text-left")
        self.assertFalse(again)  # already good: left alone
