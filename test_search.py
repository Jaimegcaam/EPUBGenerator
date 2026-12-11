import json
import unittest
from unittest.mock import patch

import paths
import search
import server

MADARA = """
<div class="row c-tabs-item__content"><div class="tab-thumb"><a href="/novelas/uno/"><img class="img-responsive" data-src="/img/uno.jpg" src="data:,"></a></div>
<div class="post-title"><h3><a href="/novelas/uno/">Novela Uno</a></h3></div></div>
<div class="row c-tabs-item__content"><div class="tab-thumb"><a href="/novelas/dos/"><img src="/img/dos.jpg"></a></div>
<div class="post-title"><h3><a href="/novelas/dos/">Novela Dos</a></h3></div></div>
"""

GRID = "<body><nav><a href='/about'>About us</a></nav><ul>" + "".join(
    f"<li><a href='/novel/n{i}'><img src='/c/{i}.jpg' alt='Titulo {i}'></a><a href='/novel/n{i}'>Titulo {i}</a></li>" for i in range(6)
) + "</ul><a href='/genre/accion'>Accion</a><a href='/novel/n1/chapter-1'>Chapter 1</a></body>"


class SearchParserTests(unittest.TestCase):
    def test_known_layout_gives_title_url_and_cover(self):
        found = search.parse_results(MADARA, "https://x.test/?s=a")
        self.assertEqual([n["title"] for n in found], ["Novela Uno", "Novela Dos"])
        self.assertEqual(found[0]["url"], "https://x.test/novelas/uno/")
        self.assertEqual(found[0]["cover"], "https://x.test/img/uno.jpg")  # lazy-loaded image, not the data: placeholder

    def test_unknown_layout_is_guessed_without_menus_genres_or_chapters(self):
        found = search.parse_results(GRID, "https://x.test/")
        self.assertEqual([n["title"] for n in found], [f"Titulo {i}" for i in range(6)])
        self.assertTrue(all(n["cover"].startswith("https://x.test/c/") for n in found))

    def test_nothing_recognisable_gives_an_empty_list(self):
        self.assertEqual(search.parse_results("<body><p>Sin resultados</p></body>", "https://x.test/"), [])


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.client = server.app.test_client()
        self.local = {"Host": "127.0.0.1:8642"}

    def test_every_site_in_the_catalog_is_usable(self):
        sites = json.loads((paths.RESOURCE_DIR / "catalog.json").read_text(encoding="utf-8"))
        ids = [s["id"] for s in sites]
        self.assertEqual(len(ids), len(set(ids)))
        for site in sites:
            self.assertIn(site["lang"], ("es", "en"))
            self.assertTrue(site["url"].startswith("https://"))
            self.assertTrue(site.get("search") or site.get("sections"), site["id"])
            if site.get("search"):
                self.assertTrue(site["search"].startswith("https://") and "{q}" in site["search"], site["id"])
            for entry in [*site.get("sections", []), *site.get("genres", [])]:
                self.assertTrue(entry["label"] and entry["url"].startswith("https://"), site["id"])
                self.assertIn("{page}", entry["url"], f"{site['id']}: {entry['label']}")
        self.assertTrue({"es", "en"} <= {s["lang"] for s in sites})

    def run_search(self, payload):
        """Post a search with the browser task replaced; returns (status, address the task would open)."""
        opened = []

        def fake_start(kind, work, visible=False):
            self.assertEqual(kind, "search")
            return "started", 200

        def fake_search_site(context, task, url):
            opened.append(url)

        with patch.object(server, "start_task", side_effect=fake_start) as start,                 patch.object(server.workflows, "search_site", side_effect=fake_search_site):
            status = self.client.post("/api/search", json=payload, headers=self.local).status_code
            if start.called:  # run the task body to learn which address it opens
                import asyncio
                asyncio.run(start.call_args.args[1](None, None))
        return status, opened[0] if opened else None

    def test_search_builds_the_site_address_and_rejects_unknown_sites(self):
        self.assertEqual(self.run_search({"site": "nope", "query": "x"}), (400, None))
        status, url = self.run_search({"site": "tunovelaligera", "query": "reencarnación & más"})
        self.assertEqual(status, 200)
        self.assertEqual(url, "https://tunovelaligera.com/?s=reencarnaci%C3%B3n+%26+m%C3%A1s&post_type=wp-manga")

    def test_no_query_shows_the_first_section(self):
        status, url = self.run_search({"site": "royalroad"})
        self.assertEqual((status, url), (200, "https://www.royalroad.com/fictions/weekly-popular?page=1"))

    def test_sections_genres_and_pages(self):
        self.assertEqual(self.run_search({"site": "novelfull", "section": 1, "page": 3})[1], "https://novelfull.com/latest-release-novel?page=3")
        status, url = self.run_search({"site": "freewebnovel", "genre": 4, "page": 2})
        self.assertEqual(status, 200)
        self.assertTrue(url.endswith("/2") and "/genre/" in url, url)
        self.assertEqual(self.run_search({"site": "scribblehub", "section": 99})[1], self.run_search({"site": "scribblehub"})[1])  # bad index -> default
        self.assertTrue(self.run_search({"site": "royalroad", "page": "abc"})[1].endswith("page=1"))

    def test_a_search_beats_the_section(self):
        status, url = self.run_search({"site": "scribblehub", "query": "dragon", "section": 2})
        self.assertIn("sh=dragon", url)

    def test_a_site_without_search_ignores_the_query(self):
        status, url = self.run_search({"site": "freewebnovel", "query": "anything"})
        self.assertEqual((status, url), (200, "https://freewebnovel.com/sort/most-popular/1"))

    def test_catalog_endpoint(self):
        sites = self.client.get("/api/catalog", headers=self.local).get_json()["sites"]
        self.assertGreaterEqual(len(sites), 2)


if __name__ == "__main__":
    unittest.main()
