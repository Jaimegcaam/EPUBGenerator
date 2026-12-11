"""Heuristics that find a novel's chapter list, chapter text and pagination without CSS knowledge."""

import re
from collections import Counter, defaultdict
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup, NavigableString, Tag

MIN_LIST_LINKS = 2
SKIPPED_ANCESTORS = {"nav", "header", "footer", "aside"}
STATE_CLASS = re.compile(r"^(active|current|selected|odd|even|first|last|hidden|show|open)$|\d", re.I)
SAFE_NAME = re.compile(r"^[A-Za-z_][\w-]*$")
CHAPTER_WORDS = re.compile(r"chapter|chương|chuong|cap[ií]tulo|cap\.|episode|\bep\b|\bch\b|第|章|話|화", re.I)
NEGATIVE_HINT = re.compile(r"comment|sidebar|footer|menu|nav|related|share|advert|banner|popup|breadcrumb", re.I)
POSITIVE_HINT = re.compile(r"content|chapter|chuong|text|reader|article|post|entry|noi_dung|story|body", re.I)
NUMBER_PATTERNS = (
    re.compile(r"(?:chapter|chương|chuong|cap[ií]tulo|cap\.?|ch\.?|episode|ep\.?|第)\s*(\d+(?:\.\d+)?)", re.I),
    re.compile(r"^\s*(\d+(?:\.\d+)?)\b"),
)
PAGE_PARAM = re.compile(r"page|trang|^p$", re.I)
PAGE_SEGMENT = re.compile(r"/((?:page|trang|p)[-_/]?)(\d+)/?$", re.I)
RELATIVE_DATE = re.compile(r"[\s.\-–|·]*(?:\d+|an?)\s+(?:second|minute|hour|day|week|month|year)s?\s+ago\s*$", re.I)
AUTHOR_TEXT = re.compile(r"(?:tác giả|author|autor|auteur)\s*[:：]\s*([^\n|<•·]{2,60})", re.I)


# --- Selectors ----------------------------------------------------------------


def _signature(tag: Tag) -> str:
    classes = [c for c in tag.get("class", []) if SAFE_NAME.match(c) and not STATE_CLASS.search(c)]
    return tag.name + "".join(f".{c}" for c in sorted(classes))


def _ancestors(tag: Tag) -> list[Tag]:
    """Ancestors from the closest parent up to (not including) body."""
    chain = []
    for parent in tag.parents:
        if parent.name in ("body", "html", "[document]"):
            break
        chain.append(parent)
    return chain


UNSTABLE_ID = re.compile(r"[0-9a-f]{8,}$|\d{4,}")  # random suffixes that change on every page load


def _safe_id(tag: Tag) -> str:
    value = tag.get("id", "")
    return value if isinstance(value, str) and SAFE_NAME.match(value) and not UNSTABLE_ID.search(value) else ""


def _select(soup: BeautifulSoup, selector: str) -> list[Tag]:
    try:
        return soup.select(selector)
    except Exception:
        return []


def _same_elements(found: list[Tag], wanted: list[Tag]) -> bool:
    return {id(el) for el in found} == {id(el) for el in wanted}


LOOSE_CLASS = re.compile(r"^([A-Za-z_][\w]*?[-_])\d+$")      # lcp_catlist-27  -> prefix "lcp_catlist-"
LOOSE_ID = re.compile(r"^([A-Za-z_][\w-]*?[-_])[0-9a-f]{6,}$|^([A-Za-z_][\w-]*?[-_])\d+$")  # lcp_instance_7d92… -> "lcp_instance_"


def _loose_signature(tag: Tag) -> str:
    """Like ``_signature`` but keeps classes/ids that end in a number or hash as prefix matches."""
    parts = [_signature(tag)]
    for name in tag.get("class", []):
        match = LOOSE_CLASS.match(name)
        if match:
            parts.append(f'[class*="{match.group(1)}"]')
            break
    tag_id = tag.get("id", "")
    match = LOOSE_ID.match(tag_id) if isinstance(tag_id, str) else None
    if match:
        parts.append(f'[id^="{match.group(1) or match.group(2)}"]')
    return "".join(parts)


def _common_ancestor(elements: list[Tag]) -> Tag:
    shared = [first for first in [elements[0]] + _ancestors(elements[0])]
    for el in elements[1:]:
        ancestors = {id(a) for a in [el] + _ancestors(el)}
        shared = [a for a in shared if id(a) in ancestors]
    return shared[0]


def _structural_path(node: Tag) -> list[str]:
    path = []
    while node is not None and node.name not in ("[document]", "html"):
        siblings = node.parent.find_all(node.name, recursive=False) if node.parent else [node]
        position = next((i for i, s in enumerate(siblings, start=1) if s is node), 1)
        path.append(f"{node.name}:nth-of-type({position})")
        node = node.parent
    return list(reversed(path))


def build_selector(soup: BeautifulSoup, elements: list[Tag], tail: str = "") -> str:
    """Shortest readable selector matching exactly *elements*.

    With ``tail="a"`` the elements are links and the selector ends in ``a``
    (``ul.list-chapter a``); otherwise it points at the element itself.
    """
    first = elements[0]
    chain = _ancestors(first)
    own = tail or _signature(first)

    wanted_links = {el.get("href") for el in elements} if tail else None

    def matches(selector: str) -> bool:
        found = _select(soup, selector)
        if wanted_links is not None:
            # A row often links the same chapter twice (title and date): what matters is the set of addresses.
            return {el.get("href") for el in found} == wanted_links
        return _same_elements(found, elements)

    if not tail and _safe_id(first) and matches(f"#{first['id']}"):
        return f"#{first['id']}"
    for ancestor in chain:
        if _safe_id(ancestor) and matches(f"#{ancestor['id']} {own}"):
            return f"#{ancestor['id']} {own}"
    if not tail and matches(own):
        return own
    for signature in (_signature, _loose_signature):
        for depth in range(1, len(chain) + 1):
            candidate = " ".join([signature(a) for a in reversed(chain[:depth])] + [own])
            if matches(candidate):
                return candidate

    # Last resort: the exact path down to the elements' common container, then "everything of that shape inside it".
    container = _common_ancestor(elements)
    base = " > ".join(_structural_path(container))
    below, node = [], first
    while node is not container and node is not None:
        below.append(own if node is first else node.name)
        node = node.parent
    for joiner in (" > ", " "):
        candidate = base + joiner + joiner.join(reversed(below))
        if matches(candidate):
            return candidate
    return " > ".join(_structural_path(first))


# --- Chapter list --------------------------------------------------------------


def _usable_link(a: Tag, base_url: str) -> str:
    href = (a.get("href") or "").strip()
    if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
        return ""
    full = urljoin(base_url, href).split("#")[0]
    base_host = urlparse(base_url).netloc.removeprefix("www.")
    if urlparse(full).netloc.removeprefix("www.") != base_host:
        return ""
    return full


def link_title(a: Tag) -> str:
    text = " ".join(a.get_text(" ", strip=True).split())
    return RELATIVE_DATE.sub("", text) or (a.get("title") or "").strip()


def _shape(url: str) -> tuple:
    parts = [p for p in urlparse(url).path.split("/") if p]
    return (len(parts), tuple(re.sub(r"\d+", "#", p) for p in parts[:-1]))


def _score_group(anchors: list[Tag], urls: list[str], base_url: str) -> float:
    unique_urls = set(urls)
    if len(unique_urls) < MIN_LIST_LINKS:
        return 0.0
    shapes = Counter(_shape(u) for u in unique_urls)
    shape_share = shapes.most_common(1)[0][1] / len(unique_urls)
    titles = [link_title(a) for a in anchors]
    unique_title_ratio = len(set(titles)) / len(titles)
    chapterish = sum(1 for t in titles if CHAPTER_WORDS.search(t) or parse_chapter_number(t) is not None) / len(titles)
    index_path = urlparse(base_url).path.rstrip("/")
    under_index = sum(1 for u in unique_urls if index_path and urlparse(u).path.startswith(index_path + "/")) / len(unique_urls)
    return (
        len(unique_urls) * (0.5 + 0.5 * shape_share) * unique_title_ratio
        * (0.4 + 0.6 * chapterish) * (0.6 + 0.4 * under_index)
    )


def detect_chapter_list(soup: BeautifulSoup, base_url: str) -> str:
    """Return a CSS selector for the chapter links, or ``""`` when no list is recognisable."""
    groups: dict[tuple, list[tuple[Tag, str]]] = defaultdict(list)
    for a in soup.find_all("a", href=True):
        url = _usable_link(a, base_url)
        if not url or not link_title(a):
            continue
        chain = _ancestors(a)
        if any(p.name in SKIPPED_ANCESTORS for p in chain):
            continue
        key = (_signature(a), *[_loose_signature(p) for p in chain])
        groups[key].append((a, url))

    best_selector, best_score = "", 0.0
    for members in groups.values():
        anchors = [a for a, _ in members]
        score = _score_group(anchors, [u for _, u in members], base_url)
        if score > best_score:
            best_score, best_selector = score, build_selector(soup, anchors, tail="a")
    return best_selector


def extract_chapter_links(soup: BeautifulSoup, base_url: str, selector: str) -> list[dict]:
    """Chapters in page order as ``{"title", "url"}``; repeated URLs are dropped."""
    chapters, seen = [], set()
    for a in _select(soup, selector):
        url = _usable_link(a, base_url)
        if not url or url in seen:
            continue
        seen.add(url)
        chapters.append({"title": link_title(a), "url": url})
    return chapters


def chapter_list_from_click(soup: BeautifulSoup, clicked: Tag, base_url: str) -> str:
    """Generalise one clicked chapter link into a selector for the whole list."""
    anchor = clicked if clicked.name == "a" else clicked.find_parent("a")
    if anchor is None:
        anchor = clicked.find("a", href=True)
    if anchor is None or not _usable_link(anchor, base_url):
        return ""
    key = (_signature(anchor), *[_loose_signature(p) for p in _ancestors(anchor)])
    members = [
        a for a in soup.find_all("a", href=True)
        if _usable_link(a, base_url) and (_signature(a), *[_loose_signature(p) for p in _ancestors(a)]) == key
    ]
    if len(members) < MIN_LIST_LINKS:
        return ""
    return build_selector(soup, members, tail="a")


# --- Pagination ----------------------------------------------------------------


def detect_pagination(soup: BeautifulSoup, page_url: str) -> str:
    """Return ``page={n}`` / ``trang-{n}`` style pattern when the list is split across pages."""
    base = urlparse(page_url)
    base_root = PAGE_SEGMENT.sub("", base.path).rstrip("/")
    votes: Counter = Counter()
    for a in soup.find_all("a", href=True):
        target = urlparse(urljoin(page_url, a["href"]))
        if target.netloc != base.netloc:
            continue
        for key, values in parse_qs(target.query).items():
            if PAGE_PARAM.search(key) and values and values[0].isdigit() and target.path.rstrip("/") == base.path.rstrip("/"):
                votes[f"{key}={{n}}"] += 1 if int(values[0]) > 1 else 0
        match = PAGE_SEGMENT.search(target.path)
        if match and PAGE_SEGMENT.sub("", target.path).rstrip("/") == base_root and int(match.group(2)) > 1:
            votes[f"{match.group(1)}{{n}}"] += 1
    return votes.most_common(1)[0][0] if votes else ""


# --- Chapter text ---------------------------------------------------------------


def _text_len(tag: Tag) -> int:
    return len(" ".join(tag.get_text(" ", strip=True).split()))


def _link_density(tag: Tag) -> float:
    total = _text_len(tag)
    if not total:
        return 1.0
    return sum(_text_len(a) for a in tag.find_all("a")) / total


def _own_text_len(tag: Tag) -> int:
    """Text held directly by *tag* or by its paragraph-like children."""
    length = 0
    for child in tag.children:
        if isinstance(child, NavigableString):
            length += len(child.strip())
        elif child.name in ("p", "span", "b", "i", "em", "strong", "font", "u"):
            length += _text_len(child)
    return length


def _hint_score(tag: Tag) -> float:
    label = " ".join([str(tag.get("id", "")), *tag.get("class", [])])
    if NEGATIVE_HINT.search(label):
        return 0.4
    if POSITIVE_HINT.search(label):
        return 1.25
    return 1.0


def detect_content_element(soup: BeautifulSoup, within: list[Tag] | None = None) -> Tag | None:
    """The block holding most of the page's prose; optionally only among *within*."""
    allowed = {id(t) for t in within} if within is not None else None
    scores: dict[int, float] = defaultdict(float)
    elements: dict[int, Tag] = {}
    for tag in soup.find_all(["div", "article", "section", "main", "td"]):
        if any(p.name in SKIPPED_ANCESTORS for p in tag.parents):
            continue
        own = _own_text_len(tag)
        if own < 25:
            continue
        for level, target in enumerate([tag, tag.parent]):
            if target is None or target.name in ("body", "html", "[document]"):
                continue
            scores[id(target)] += own * (1 if level == 0 else 0.5)
            elements[id(target)] = target

    best, best_score = None, 0.0
    for key, raw in scores.items():
        tag = elements[key]
        if allowed is not None and key not in allowed:
            continue
        score = raw * _hint_score(tag) * (1 - _link_density(tag))
        if score > best_score:
            best, best_score = tag, score
    return best


def detect_content_selector(html: str) -> str:
    """Selector for the chapter text of a chapter page, or ``""`` if none stands out."""
    soup = BeautifulSoup(html, "lxml")
    element = detect_content_element(soup)
    if element is None or _text_len(element) < 200:
        return ""
    return build_selector(soup, [element])


def content_from_click(soup: BeautifulSoup, clicked: Tag) -> str:
    """Selector for the text block that contains a clicked paragraph."""
    chain = [clicked, *clicked.parents]
    element = detect_content_element(soup, within=chain)
    if element is None or _text_len(element) < 200:
        return ""
    return build_selector(soup, [element])


# --- Book info -------------------------------------------------------------------


def detect_book_info(html: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    title = ""
    heading = soup.find("h1")
    if heading:
        title = " ".join(heading.get_text(" ", strip=True).split())
    if not title:
        og = soup.find("meta", property="og:title")
        title = (og.get("content") if og else "") or ""
    if not title and soup.title:
        title = re.split(r"\s[-|–—]\s", soup.title.get_text(strip=True))[0]

    author = ""
    meta = soup.find("meta", attrs={"name": "author"})
    if meta and meta.get("content"):
        author = meta["content"].strip()
    if not author:
        itemprop = soup.find(attrs={"itemprop": "author"})
        if itemprop:
            author = " ".join(itemprop.get_text(" ", strip=True).split())
    if not author:
        match = AUTHOR_TEXT.search(soup.get_text("\n"))
        if match:
            author = match.group(1).strip()

    language = (soup.html.get("lang") if soup.html else "") or ""
    return {"title": title.strip(), "author": author.strip(), "language": language.split("-")[0].lower()}


# --- Cover and source site ------------------------------------------------------------

COVER_HINT = re.compile(r"cover|poster|thumb|portada|book[-_]?img|novel[-_]?img|story[-_]?img|summary_image|bookimg", re.I)
NOT_A_COVER = re.compile(r"logo|icon|avatar|sprite|favicon|banner|loading|placeholder|ads?[-_/]", re.I)
COVER_META = (
    {"property": "og:image"},
    {"property": "og:image:secure_url"},
    {"name": "twitter:image"},
    {"name": "twitter:image:src"},
)


def _image_source(img: Tag) -> str:
    for attribute in ("data-src", "data-lazy-src", "data-original", "src"):
        value = (img.get(attribute) or "").strip()
        if value and not value.startswith("data:"):
            return value
    return ""


def detect_cover_url(html: str, base_url: str) -> str:
    """The address of the book's cover image on the novel page, or ``""`` if none is found."""
    soup = BeautifulSoup(html, "lxml")
    for attrs in COVER_META:
        tag = soup.find("meta", attrs=attrs)
        if tag and tag.get("content", "").strip():
            return urljoin(base_url, tag["content"].strip())
    link = soup.find("link", rel="image_src")
    if link and link.get("href"):
        return urljoin(base_url, link["href"].strip())
    for img in soup.find_all("img"):
        source = _image_source(img)
        if not source or NOT_A_COVER.search(source):
            continue
        parent = img.parent
        context = " ".join([
            " ".join(img.get("class", [])), img.get("id", ""), img.get("alt", ""), img.get("itemprop", ""), source,
            " ".join(parent.get("class", [])) if parent else "", parent.get("id", "") if parent else "",
        ])
        if COVER_HINT.search(context) or img.get("itemprop") == "image":
            return urljoin(base_url, source)
    return ""


def detect_site_name(html: str, url: str) -> str:
    """The name of the website the novel comes from (``og:site_name``, else its domain)."""
    soup = BeautifulSoup(html, "lxml")
    for attrs in ({"property": "og:site_name"}, {"name": "application-name"}):
        tag = soup.find("meta", attrs=attrs)
        if tag and tag.get("content", "").strip():
            return " ".join(tag["content"].split())[:80]
    return (urlparse(url).hostname or "").removeprefix("www.")


# --- Chapter checks -----------------------------------------------------------------


def parse_chapter_number(title: str) -> float | None:
    for pattern in NUMBER_PATTERNS:
        match = pattern.search(title or "")
        if match:
            return float(match.group(1))
    return None


def check_chapters(chapters: list[dict]) -> dict:
    """Add ``number`` and ``warnings`` to each chapter and say whether the list looks reversed."""
    numbers = [parse_chapter_number(c["title"]) for c in chapters]
    pairs = [(a, b) for a, b in zip(numbers, numbers[1:]) if a is not None and b is not None]
    descending = sum(1 for a, b in pairs if b < a)
    ascending = sum(1 for a, b in pairs if b > a)
    reversed_list = bool(pairs) and descending > ascending * 2

    title_counts = Counter(" ".join(c["title"].split()).casefold() for c in chapters if c["title"])
    previous = None
    gaps = 0
    for chapter, number in zip(chapters, numbers):
        warnings = []
        if not chapter["title"]:
            warnings.append("Sin título")
        elif title_counts[" ".join(chapter["title"].split()).casefold()] > 1:
            warnings.append("Título repetido")
        if number is not None and previous is not None and not reversed_list:
            if number - previous > 1:
                warnings.append(f"Salta del {previous:g} al {number:g}")
                gaps += 1
            elif number <= previous:
                warnings.append(f"Número {number:g} repetido o desordenado")
        chapter["number"] = number
        chapter["warnings"] = warnings
        if number is not None:
            previous = number

    return {
        "reversed": reversed_list,
        "warnings": sum(1 for c in chapters if c["warnings"]),
        "gaps": gaps,
    }
