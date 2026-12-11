import unittest

from bs4 import BeautifulSoup

from detect import (
    chapter_list_from_click,
    check_chapters,
    content_from_click,
    detect_book_info,
    detect_chapter_list,
    detect_content_selector,
    detect_pagination,
    extract_chapter_links,
    parse_chapter_number,
)

BASE = "https://novels.example/the-long-road/"
PARAGRAPH = "The wind crossed the empty valley and nobody answered. " * 6


def index_page(titles, slugs=None):
    slugs = slugs or [f"entry-{i}" for i in range(len(titles))]
    items = "".join(f'<li class="item"><a href="/the-long-road/{s}">{t}</a></li>' for t, s in zip(titles, slugs))
    recommended = "".join(f'<li><a href="/novel-{n}/">Other novel {n}</a></li>' for n in range(5))
    return f"""<html lang="es"><head><title>The Long Road - Novels</title></head><body>
      <header><a href="/">Home</a><a href="/about">About</a></header>
      <h1>The Long Road</h1><p>Author: Ana Pérez</p>
      <ul class="latest"><li><a href="/the-long-road/entry-9">Newest</a></li></ul>
      <div id="chapters"><ul class="list-chapter">{items}</ul></div>
      <ul class="recommended">{recommended}</ul>
      <div class="pager"><a href="?page=1">1</a><a href="?page=2">2</a></div>
    </body></html>"""


class ChapterListTests(unittest.TestCase):
    def test_finds_chapters_whose_urls_do_not_contain_a_chapter_number(self):
        titles = ["The Boy", "A Stranger Arrives", "Old Debts", "Into the Forest", "The Bridge"]
        slugs = ["the-boy", "a-stranger", "old-debts", "forest", "bridge"]
        soup = BeautifulSoup(index_page(titles, slugs), "lxml")

        selector = detect_chapter_list(soup, BASE)
        chapters = extract_chapter_links(soup, BASE, selector)

        self.assertEqual([c["title"] for c in chapters], titles)
        self.assertEqual(chapters[0]["url"], "https://novels.example/the-long-road/the-boy")

    def test_ignores_the_shorter_latest_block_and_recommended_novels(self):
        soup = BeautifulSoup(index_page([f"Chapter {n}" for n in range(1, 21)]), "lxml")
        selector = detect_chapter_list(soup, BASE)
        self.assertEqual(len(extract_chapter_links(soup, BASE, selector)), 20)

    def test_returns_nothing_when_there_is_no_list(self):
        soup = BeautifulSoup("<html><body><a href='/'>Home</a><p>Hello</p></body></html>", "lxml")
        self.assertEqual(detect_chapter_list(soup, BASE), "")

    def test_one_click_on_a_chapter_selects_the_whole_list(self):
        soup = BeautifulSoup(index_page([f"Part {n}" for n in range(8)]), "lxml")
        clicked = soup.select("ul.list-chapter li")[3]
        selector = chapter_list_from_click(soup, clicked, BASE)
        self.assertEqual(len(extract_chapter_links(soup, BASE, selector)), 8)

    def test_publication_dates_are_not_part_of_the_title(self):
        html = (
            "<ul class='c'><li><a href='/n/a'>Ch. 37 Battling The Sandworm. 6 months ago</a></li>"
            "<li><a href='/n/b'><span>Ch. 38 Dust</span><time>an hour ago</time></a></li></ul>"
        )
        chapters = extract_chapter_links(BeautifulSoup(html, "lxml"), BASE, "ul.c a")
        self.assertEqual([c["title"] for c in chapters], ["Ch. 37 Battling The Sandworm", "Ch. 38 Dust"])

    def test_repeated_urls_are_dropped(self):
        html = "<ul class='c'>" + "<li><a href='/n/a'>One</a></li><li><a href='/n/a'>One again</a></li><li><a href='/n/b'>Two</a></li></ul>"
        soup = BeautifulSoup(html, "lxml")
        self.assertEqual(len(extract_chapter_links(soup, BASE, "ul.c a")), 2)


class PaginationTests(unittest.TestCase):
    def test_query_pagination(self):
        soup = BeautifulSoup(index_page(["A", "B", "C"]), "lxml")
        self.assertEqual(detect_pagination(soup, BASE), "page={n}")

    def test_path_pagination(self):
        html = '<a href="/the-long-road/trang-2/">2</a><a href="/the-long-road/trang-3/">3</a>'
        self.assertEqual(detect_pagination(BeautifulSoup(html, "lxml"), BASE), "trang-{n}")

    def test_no_pagination(self):
        self.assertEqual(detect_pagination(BeautifulSoup("<a href='/x'>x</a>", "lxml"), BASE), "")


class ContentTests(unittest.TestCase):
    def chapter_html(self, wrapper):
        return f"""<html><body>
          <header><a href="/">Home</a></header>
          <div class="sidebar"><a href="/a">Popular</a><a href="/b">New</a></div>
          {wrapper}
          <div class="comments"><p>Great chapter!</p></div>
        </body></html>"""

    def test_finds_paragraph_text(self):
        wrapper = '<div id="reader"><h2>Chapter 1</h2>' + f"<p>{PARAGRAPH}</p>" * 4 + "</div>"
        html = self.chapter_html(wrapper)
        selector = detect_content_selector(html)
        self.assertEqual(selector, "#reader")

    def test_finds_text_separated_by_line_breaks(self):
        wrapper = '<div class="chapter-body">' + (PARAGRAPH + "<br><br>") * 4 + "</div>"
        selector = detect_content_selector(self.chapter_html(wrapper))
        self.assertEqual(selector, "div.chapter-body")

    def test_short_pages_give_no_selector(self):
        self.assertEqual(detect_content_selector("<html><body><div>Hello</div></body></html>"), "")

    def test_click_on_a_paragraph_selects_its_text_block(self):
        wrapper = '<div class="chapter-body">' + f"<p>{PARAGRAPH}</p>" * 4 + "</div>"
        soup = BeautifulSoup(self.chapter_html(wrapper), "lxml")
        clicked = soup.select("div.chapter-body p")[1]
        self.assertEqual(content_from_click(soup, clicked), "div.chapter-body")


class BookInfoTests(unittest.TestCase):
    def test_reads_title_author_and_language(self):
        info = detect_book_info(index_page(["A", "B"]))
        self.assertEqual(info, {"title": "The Long Road", "author": "Ana Pérez", "language": "es"})


class ChapterCheckTests(unittest.TestCase):
    def numbered(self, numbers):
        return [{"title": f"Chapter {n}", "url": f"/{n}"} for n in numbers]

    def test_parses_numbers_in_several_languages(self):
        self.assertEqual(parse_chapter_number("Chương 12: Gặp gỡ"), 12)
        self.assertEqual(parse_chapter_number("Capítulo 7"), 7)
        self.assertEqual(parse_chapter_number("第15章 夜"), 15)
        self.assertEqual(parse_chapter_number("12. The Bridge"), 12)
        self.assertIsNone(parse_chapter_number("The Bridge"))

    def test_clean_list_has_no_warnings(self):
        chapters = self.numbered([1, 2, 3, 4])
        summary = check_chapters(chapters)
        self.assertEqual(summary, {"reversed": False, "warnings": 0, "gaps": 0})

    def test_reports_gaps_and_repeats(self):
        chapters = self.numbered([1, 2, 5, 6, 6])
        summary = check_chapters(chapters)
        self.assertEqual(summary["gaps"], 1)
        self.assertIn("Salta del 2 al 5", chapters[2]["warnings"])
        self.assertTrue(any("repetido" in w for w in chapters[4]["warnings"]))

    def test_detects_reversed_list(self):
        chapters = self.numbered([5, 4, 3, 2, 1])
        summary = check_chapters(chapters)
        self.assertTrue(summary["reversed"])
        self.assertEqual(summary["warnings"], 0)

    def test_flags_empty_and_repeated_titles(self):
        chapters = [{"title": "", "url": "/a"}, {"title": "Same", "url": "/b"}, {"title": "same", "url": "/c"}]
        check_chapters(chapters)
        self.assertEqual(chapters[0]["warnings"], ["Sin título"])
        self.assertEqual(chapters[1]["warnings"], ["Título repetido"])



class RandomIdListTests(unittest.TestCase):
    """A WordPress 'List Category Posts' list: numeric classes, per-load random ids, a paginator next to the links."""

    def page(self, token):
        items = "".join(f'<li class="{n}"><a href="/novela/capitulo-{n}/">Capítulo {n}</a></li>' for n in range(70, 0, -1))
        pager = "".join(f"<li><a href='/n/?lcp_page0={n}'>{n}</a></li>" for n in range(2, 7))
        return (
            f'<body><div><p><span><ul class="lcp_catlist-27" id="lcp_instance_{token}">'
            f'<ul class="lco30" id="lcp_instance_{token[::-1]}">{items}</ul>'
            f"<ul id='lcp_paginator_{token}'>{pager}</ul></ul></span></p></div></body>"
        )

    def test_selector_keeps_working_when_the_random_ids_change(self):
        from bs4 import BeautifulSoup
        from detect import detect_chapter_list, extract_chapter_links

        base = "https://x.test/n/?lcp_page0=1"
        selector = detect_chapter_list(BeautifulSoup(self.page("7d929d03d730"), "lxml"), base)
        for token in ("7d929d03d730", "aee35defb238"):
            links = extract_chapter_links(BeautifulSoup(self.page(token), "lxml"), base, selector)
            self.assertEqual(len(links), 70, selector)
            self.assertTrue(all(link["title"].startswith("Capítulo") for link in links))  # no paginator numbers


if __name__ == "__main__":
    unittest.main()
