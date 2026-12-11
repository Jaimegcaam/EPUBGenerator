"""Reads a website's search (or "popular") page and returns the novels it lists: title, address and cover."""

import re
from collections import Counter, defaultdict
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Tag

from detect import _ancestors, _loose_signature, _signature, link_title

MAX_RESULTS = 48
CHAPTER_URL = re.compile(r"chapter|capitulo|capítulo|/chuong|/c/\d|/ch-?\d|episode|/read/|/volume", re.I)
NOT_A_NOVEL = re.compile(
    r"/(?:genre|genres|genero|generos|género|géneros|tag|tags|etiqueta|etiquetas|category|categories|categoria|categoría|"
    r"author|autor|autores|artista|artist|user|login|register|signup|"
    r"contact|about|privacy|terms|dmca|faq|page|latest|popular|ranking|search|bookmark|forum|blog)(?:/|$|\?)",
    re.I,
)

# Layouts shared by many sites (WordPress "Madara" and similar): card selector, title link, cover image.
KNOWN_LAYOUTS = (
    (".c-tabs-item__content", ".post-title a, h3 a, h4 a"),
    (".page-item-detail", ".post-title a, h3 a, h5 a"),
    (".popular-item-wrap", ".post-title a, h5 a"),
    (".novel-item", "a.novel-title, h3 a, h4 a, h2 a, a[title]"),
    (".li-row", "h3 a, .tit a"),
    (".fiction-list-item", "h2 a, h3 a"),
    (".col-truyen-main .list-truyen .row", "h3.truyen-title a, h3 a"),
)


def _image_url(img: Tag, base_url: str) -> str:
    for attribute in ("data-src", "data-lazy-src", "data-original", "src"):
        value = (img.get(attribute) or "").strip()
        if value and not value.startswith("data:"):
            return urljoin(base_url, value)
    srcset = (img.get("srcset") or img.get("data-srcset") or "").split(",")[0].strip().split(" ")[0]
    return urljoin(base_url, srcset) if srcset else ""


def _same_site(url: str, base_url: str) -> bool:
    return urlparse(url).netloc.removeprefix("www.") == urlparse(base_url).netloc.removeprefix("www.")


def _clean(text: str) -> str:
    return " ".join((text or "").split())


def _from_known_layouts(soup: BeautifulSoup, base_url: str) -> list[dict]:
    for card_selector, title_selector in KNOWN_LAYOUTS:
        results, seen = [], set()
        for card in soup.select(card_selector):
            link = card.select_one(title_selector)
            if link is None or not link.get("href"):
                continue
            url = urljoin(base_url, link["href"]).split("#")[0]
            title = _clean(link.get_text(" ")) or _clean(link.get("title", ""))
            if not title or url in seen or CHAPTER_URL.search(urlparse(url).path):
                continue
            seen.add(url)
            img = card.find("img")
            results.append({"title": title, "url": url, "cover": _image_url(img, base_url) if img else ""})
        if len(results) >= 1:
            return results
    return []


def _card_cover(anchor: Tag, url: str, base_url: str) -> str:
    """The picture that goes with a result: inside the link, or in the closest block that holds only this novel."""
    node = anchor
    for _ in range(4):
        img = node.find("img")
        if img is not None:
            return _image_url(img, base_url)
        parent = node.parent
        if parent is None or parent.name in ("body", "html"):
            break
        other_links = {urljoin(base_url, a["href"]).split("#")[0] for a in parent.find_all("a", href=True)}
        if len(other_links - {url}) > 3:  # the block already holds other novels
            break
        node = parent
    return ""


def _generic(soup: BeautifulSoup, base_url: str) -> list[dict]:
    groups: dict[tuple, list[tuple[Tag, str, str]]] = defaultdict(list)
    for a in soup.find_all("a", href=True):
        url = urljoin(base_url, a["href"].strip()).split("#")[0]
        path = urlparse(url).path
        if not url.startswith("http") or not _same_site(url, base_url) or path.strip("/") == "":
            continue
        if CHAPTER_URL.search(path) or NOT_A_NOVEL.search(path):
            continue
        chain = _ancestors(a)
        if any(p.name in ("nav", "header", "footer") for p in chain):
            continue
        img = a.find("img")
        title = link_title(a) or _clean(a.get("title", "")) or (_clean(img.get("alt", "")) if img else "")
        if len(title) < 3 or title.isdigit():
            continue
        groups[(_signature(a), *[_loose_signature(p) for p in chain[:6]])].append((a, url, title))

    best, best_score = [], 0.0
    for members in groups.values():
        urls = {url for _, url, _ in members}
        if len(urls) < 3:
            continue
        shapes = Counter(len([p for p in urlparse(u).path.split("/") if p]) for u in urls)
        shape_share = shapes.most_common(1)[0][1] / len(urls)
        score = len(urls) * shape_share * (len({t for _, _, t in members}) / len(members))
        if score > best_score:
            best, best_score = members, score

    results, seen = [], set()
    for anchor, url, title in best:
        if url in seen:
            continue
        seen.add(url)
        results.append({"title": title, "url": url, "cover": _card_cover(anchor, url, base_url)})
    return results


def parse_results(html: str, base_url: str) -> list[dict]:
    """Novels listed on a search/popular page, best guess first. May be empty."""
    soup = BeautifulSoup(html, "lxml")
    results = _from_known_layouts(soup, base_url) or _generic(soup, base_url)
    return results[:MAX_RESULTS]
