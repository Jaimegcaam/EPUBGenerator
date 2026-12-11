import unittest

import adapters

TOC = """<ol class="toc_ol">
<li class="toc_w" order="3"><a class="toc_a" href="https://x.test/c/3">Three</a></li>
<li class="toc_w" order="1"><a class="toc_a" href="https://x.test/c/1">One</a></li>
<li class="toc_w" order="2"><a class="toc_a" href="https://x.test/c/2"> Two  </a></li></ol>"""


class AdapterTests(unittest.TestCase):
    def test_scribblehub_index_is_sorted_oldest_first(self):
        found = adapters.parse_scribblehub_toc(TOC)
        self.assertEqual([c["title"] for c in found], ["One", "Two", "Three"])

    def test_only_the_latest_chapters_are_completed_to_the_whole_book(self):
        latest = [{"title": f"Chapter {n} Title", "url": f"https://x.test/novel/a/chapter-{n}"} for n in (3267, 3266, 3265)]
        whole = adapters.complete_numbered_chapters(latest)
        self.assertEqual(len(whole), 3267)
        self.assertEqual(whole[0], {"title": "Chapter 1", "url": "https://x.test/novel/a/chapter-1"})
        self.assertEqual(whole[3266]["url"], "https://x.test/novel/a/chapter-3267")
        self.assertEqual(whole[3264]["title"], "Chapter 3265 Title")

    def test_other_address_shapes_are_left_alone(self):
        self.assertIsNone(adapters.complete_numbered_chapters([{"title": "a", "url": f"https://x.test/{s}"} for s in ("x", "y", "z")]))
        full = [{"title": str(n), "url": f"https://x.test/chapter-{n}"} for n in range(1, 11)]
        self.assertIsNone(adapters.complete_numbered_chapters(full))  # already complete: nothing to add


if __name__ == "__main__":
    unittest.main()
