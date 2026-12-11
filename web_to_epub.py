"""Engine: load pages in the browser, validate and clean chapter text, write the EPUB."""

import asyncio
import html as html_lib
import io
import os
import re
import statistics
import time
import uuid
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup
from ebooklib import epub
from PIL import Image, UnidentifiedImageError

INITIAL_CONTENT_MIN_CHARS = 500
CONTENT_LENGTH_RATIO = 0.25
CONTENT_WAIT_TIMEOUT_MS = 30_000
CHAPTER_FETCH_ATTEMPTS = 2
PROTECTION_WAIT_SECONDS = 300
CHECK_GRACE_SECONDS = 25
EMPTY_GIVE_UP_SECONDS = 8
RATE_LIMIT_MARKERS = ("too many requests", "rate limited", "rate limit exceeded", "error 1015")
LOADING_TEXT_MARKERS = (
    "waiting for content to load",
    "đang tải",
    "bat javascript",
    "bật javascript",
)

EPUB_CSS = """\
body { font-family: Georgia, "Times New Roman", serif; line-height: 1.65; margin: 0 4%; }
h2 { font-size: 1.35em; line-height: 1.3; text-align: center; margin: 1.8em 0 1.2em; }
p { margin: 0 0 0.9em; }
img { max-width: 100%; }
.title-page { text-align: center; margin: 22% 0 0; }
.title-page h1 { font-size: 1.9em; line-height: 1.25; margin: 0 0 0.6em; }
.title-page .author { font-size: 1.15em; margin: 0 0 2.4em; }
.title-page .source { font-size: 0.85em; color: #666; margin: 0; }
"""
COVER_MAX_BYTES = 12 * 1024 * 1024
COVER_MAX_SIDE = 1600

REMOVED_TAGS = ("script", "style", "iframe", "noscript", "form", "button", "input", "select", "textarea", "ins", "svg")
KEPT_ATTRIBUTES = ("href", "src", "alt", "title")


# --- Text validation ---------------------------------------------------------


def normalize_content_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def content_minimum(validated_lengths: list[int]) -> int:
    """Return the site-agnostic minimum length for the next chapter."""
    if not validated_lengths:
        return INITIAL_CONTENT_MIN_CHARS
    return max(1, int(statistics.median(validated_lengths) * CONTENT_LENGTH_RATIO))


def validate_content_text(text: str, validated_lengths: list[int]) -> tuple[bool, str, int, int]:
    """Validate chapter text without relying on a site-specific loading selector."""
    normalized = normalize_content_text(text)
    character_count = len(normalized)
    required_minimum = content_minimum(validated_lengths)
    lower_text = normalized.casefold()

    if any(marker.casefold() in lower_text for marker in LOADING_TEXT_MARKERS):
        return False, "loading placeholder detected", character_count, required_minimum
    if character_count < required_minimum:
        return False, "content shorter than required minimum", character_count, required_minimum
    return True, "", character_count, required_minimum


# --- Page reading ------------------------------------------------------------

# Some sites, including mongtruyen.com, render the chapter inside a closed
# Shadow DOM. The page exposes a small bridge for its own reader, but the
# content is intentionally absent from page.content() and normal locators.
SHADOW_CONTENT_SCRIPT = """selector => {
    const host = document.querySelector(selector);
    if (!host || host.id !== "noi_dung_truyen") return null;

    const bridge = window.mtChapterShadow;
    if (!bridge || typeof bridge.querySelectorAll !== "function") {
        return {text: "", html: ""};
    }

    const nodes = Array.from(bridge.querySelectorAll("*"));
    const topLevelNodes = nodes.filter(node => {
        const parent = node.parentElement;
        return parent && parent.classList && parent.classList.contains("chapter-text");
    });

    return {
        text: topLevelNodes.map(node => node.innerText || node.textContent || "").join(" "),
        html: topLevelNodes.map(node => node.outerHTML).join(""),
    };
}"""


def is_cloudflare_challenge(html: str, required_selector: str = "") -> bool:
    """Detect an actual challenge page, not merely Cloudflare scripts in normal HTML."""
    if not html:
        return False

    soup = BeautifulSoup(html, "lxml")
    if required_selector:
        try:
            selected = soup.select(required_selector)
        except Exception:
            selected = []
        if selected and any(element.get_text(" ", strip=True) for element in selected):
            return False

    title = soup.title.get_text(" ", strip=True).casefold() if soup.title else ""
    body = soup.body.get_text(" ", strip=True) if soup.body else ""
    normalized_body = normalize_content_text(body).casefold()
    if "just a moment" in title or "performing security verification" in title:
        return True
    if "performing security verification" in normalized_body:
        return True
    if "attention required" in title and "cloudflare" in title:  # Cloudflare's "you have been blocked" page
        return True
    if len(normalized_body) < 1500 and ("verify you are human" in normalized_body or "checking your browser" in normalized_body):
        return True
    return "challenges.cloudflare.com" in html and len(normalized_body) < 1000


class ProtectionTimeout(RuntimeError):
    """The page kept showing a security check after the wait ran out."""


class NeedsHuman(ProtectionTimeout):
    """A security check appeared while working in the background: a person has to pass it in a window."""


class RateLimited(RuntimeError):
    """The site asked us to slow down; *retry_after* is its hint in seconds (0 if none)."""

    def __init__(self, retry_after: float = 0):
        super().__init__("rate limited")
        self.retry_after = retry_after


def is_rate_limit_page(html: str) -> bool:
    """A short error page saying the site is limiting requests (a real chapter is much longer)."""
    text = normalize_content_text(BeautifulSoup(html or "", "lxml").get_text(" ")).casefold()
    return len(text) < 1500 and any(marker in text for marker in RATE_LIMIT_MARKERS)


async def open_page(page, url: str, selector: str = "", on_blocked=None, timeout_s: int = PROTECTION_WAIT_SECONDS) -> str:
    """Load *url* and return its HTML, waiting for a person to pass any security check.

    Raises RateLimited when the site answers 429 or shows a "too many requests" page.
    """
    response = await page.goto(url, wait_until="domcontentloaded", timeout=60000)
    if response is not None and response.status == 429:
        retry_after = (await response.all_headers()).get("retry-after", "")
        raise RateLimited(float(retry_after) if retry_after.isdigit() else 0)
    try:
        await page.wait_for_load_state("networkidle", timeout=8000)
    except Exception:
        pass

    context = getattr(page, "context", None)
    reveal, conceal = getattr(context, "epubgen_reveal", None), getattr(context, "epubgen_conceal", None)
    deadline = time.monotonic() + timeout_s
    grace_ends = time.monotonic() + CHECK_GRACE_SECONDS  # many checks pass by themselves; a person is the last resort
    revealed = False
    try:
        while True:
            try:
                html = await page.content()
            except Exception:
                # The page is navigating (typically right after the check is solved).
                await page.wait_for_timeout(1000)
                continue
            if is_rate_limit_page(html):
                raise RateLimited()
            if not is_cloudflare_challenge(html, selector):
                return html
            if not revealed and time.monotonic() > grace_ends:
                revealed = True
                if reveal is not None:
                    await reveal(page)  # window on screen, in front
                else:
                    await page.bring_to_front()
                if on_blocked:
                    on_blocked()
            if time.monotonic() > deadline:
                raise ProtectionTimeout("security check not completed")
            await page.wait_for_timeout(1500)
    finally:
        if revealed and conceal is not None:
            await conceal()  # solved (or given up): the window goes away again


async def page_selected_content_text(page, selector: str) -> str:
    """Read selected text from normal DOM or a site's exposed Shadow DOM bridge."""
    shadow_content = await page.evaluate(SHADOW_CONTENT_SCRIPT, selector)
    if shadow_content is not None:
        return normalize_content_text(shadow_content.get("text", ""))
    texts = await page.locator(selector).all_inner_texts()
    return normalize_content_text(" ".join(texts))


def extract_content(html: str, selector: str, base_url: str) -> tuple[str, str]:
    soup = BeautifulSoup(html, "lxml")
    title_tag = soup.find("title")
    title = title_tag.get_text(strip=True) if title_tag else "Untitled"
    elements = soup.select(selector)
    if not elements:
        return title, ""
    parts = []
    for el in elements:
        for img in el.find_all("img"):
            src = img.get("src")
            if src:
                img["src"] = urljoin(base_url, src)
        for a in el.find_all("a"):
            href = a.get("href")
            if href:
                a["href"] = urljoin(base_url, href)
        parts.append(str(el))
    return title, "\n".join(parts)


async def extract_page_content(page, selector: str, base_url: str) -> str:
    """Return the chapter HTML from the normal DOM or a closed Shadow DOM."""
    html = await page.content()
    shadow_content = await page.evaluate(SHADOW_CONTENT_SCRIPT, selector)
    if shadow_content is None:
        return extract_content(html, selector, base_url)[1]
    wrapped = f"<div id='__wte_shadow_content'>{shadow_content.get('html', '')}</div>"
    return extract_content(wrapped, "#__wte_shadow_content", base_url)[1]


async def wait_for_valid_content(page, selector: str, validated_lengths: list[int], timeout_ms: int = CONTENT_WAIT_TIMEOUT_MS):
    """Poll the selected content until it passes the generic chapter validator."""
    started = time.monotonic()
    deadline = started + (timeout_ms / 1000)
    last_reason = "content selector not found"
    last_count = 0
    required_minimum = content_minimum(validated_lengths)

    while True:
        try:
            text = await page_selected_content_text(page, selector)
            valid, reason, count, required_minimum = validate_content_text(text, validated_lengths)
            last_reason, last_count = reason, count
            if valid:
                return True, "", count, required_minimum
        except Exception:
            last_reason = "content selector not found"

        now = time.monotonic()
        if now >= deadline or (last_count == 0 and now - started >= EMPTY_GIVE_UP_SECONDS):
            # nothing at all under the selector after a few seconds: waiting longer only wastes time
            return False, last_reason, last_count, required_minimum
        await page.wait_for_timeout(500)


async def fetch_chapter(
    page,
    url: str,
    selector: str,
    validated_lengths: list[int],
    delay: float = 0,
    max_attempts: int = CHAPTER_FETCH_ATTEMPTS,
    timeout_ms: int = CONTENT_WAIT_TIMEOUT_MS,
    on_blocked=None,
):
    """Load a chapter until its text is valid.

    Returns ``({"html", "chars"}, None)`` on success, or ``(None, failure)``
    where *failure* carries the reason and whatever partial text was found.
    """
    last_reason = "unknown error"
    last_count = 0
    required_minimum = content_minimum(validated_lengths)

    for attempt in range(1, max_attempts + 1):
        try:
            await open_page(page, url, selector=selector, on_blocked=on_blocked)
            if delay > 0:
                await page.wait_for_timeout(delay * 1000)

            valid, reason, count, required_minimum = await wait_for_valid_content(
                page, selector, validated_lengths, timeout_ms
            )
            last_reason, last_count = reason, count
            if valid:
                content = await extract_page_content(page, selector, url)
                validated_lengths.append(count)
                return {"html": clean_chapter_html(content), "chars": count}, None
        except asyncio.CancelledError:
            raise
        except (ProtectionTimeout, RateLimited):
            raise
        except Exception as exc:
            last_reason = str(exc)

    partial = ""
    try:
        partial = clean_chapter_html(await extract_page_content(page, selector, url))
    except Exception:
        pass
    return None, {
        "reason": last_reason,
        "character_count": last_count,
        "required_minimum": required_minimum,
        "attempts": max_attempts,
        "html": partial,
    }


FAST_FETCH_SCRIPT = """async (url) => {
    const response = await fetch(url, {credentials: 'include', headers: {'Accept': 'text/html'}});
    return {status: response.status, retry: response.headers.get('retry-after') || '', text: await response.text()};
}"""


async def fetch_chapter_fast(page, url: str, selector: str, validated_lengths: list[int]):
    """Read a chapter by asking for its HTML from inside an already-open page of the same site.

    Much lighter than loading the page in the browser (no scripts, images or waiting). Returns
    ``{"html", "chars"}`` or ``None`` when this way does not give valid text (the text is built by scripts, the
    site wants a check…): the caller then loads the page normally. Raises RateLimited when the site says so.
    """
    try:
        response = await page.evaluate(FAST_FETCH_SCRIPT, url)
    except Exception:
        return None  # another origin, a network hiccup…
    status = response.get("status", 0)
    if status == 429:
        retry = response.get("retry", "")
        raise RateLimited(float(retry) if retry.isdigit() else 0)
    html = response.get("text", "")
    if status >= 400 or not html or is_rate_limit_page(html) and status != 200:
        return None
    if is_cloudflare_challenge(html, selector):
        return None
    if is_rate_limit_page(html):
        raise RateLimited()
    soup = BeautifulSoup(html, "lxml")
    try:
        elements = soup.select(selector)
    except Exception:
        return None
    text = normalize_content_text(" ".join(el.get_text(" ") for el in elements))
    valid, _reason, count, _minimum = validate_content_text(text, validated_lengths)
    if not valid:
        return None
    validated_lengths.append(count)
    return {"html": clean_chapter_html(extract_content(html, selector, url)[1]), "chars": count}


async def fetch_html_fast(page, url: str):
    """The HTML of *url* asked for from inside the open page (same site), or ``None`` if that does not work.
    Raises RateLimited when the site says to slow down."""
    try:
        response = await page.evaluate(FAST_FETCH_SCRIPT, url)
    except Exception:
        return None
    status = response.get("status", 0)
    if status == 429:
        retry = response.get("retry", "")
        raise RateLimited(float(retry) if retry.isdigit() else 0)
    html = response.get("text", "")
    if status != 200 or not html or is_cloudflare_challenge(html):
        return None
    if is_rate_limit_page(html):
        raise RateLimited()
    return html


# --- Chapter HTML ------------------------------------------------------------


# Blocks that sit inside the chapter container but are not story: bookmark boxes, banners, share buttons, comments…
JUNK_BLOCK = re.compile(
    r"(?<![a-z])(ads?|adsbygoogle|advert\w*|banner|share|sharing|social|modal|popup|bookmark\w*|cbxwpbk\w*|newsletter|"
    r"subscribe|donat\w*|patreon|related|breadcrumb\w*|comments?|chapter-?nav\w*|nav-?links?|login|footer|"
    r"sponsor\w*|promo\w*|app-?download|rating|reactions?)(?![a-z])",
    re.I,
)
DOMAIN_ONLY = re.compile(r"^(?:https?://)?(?:www\.)?[\w-]+(?:\.[\w-]+)+/?$")


def _is_junk_block(tag) -> bool:
    labels = [*(tag.get("class") or []), tag.get("id") or ""]
    return any(JUNK_BLOCK.search(label) for label in labels if isinstance(label, str))


def _strip_trailing_noise(soup) -> None:
    """Empty blocks and lone site-address watermarks left at the very end of the text."""
    root = soup.body or soup
    while True:
        last = next((c for c in reversed(root.contents) if not (isinstance(c, str) and not c.strip())), None)
        if last is None:
            return
        if getattr(last, "name", None) in ("div", "span", "section") and len(root.contents) == 1:
            root = last  # one wrapper around everything: clean inside it
            continue
        text = last.get_text(" ", strip=True) if hasattr(last, "get_text") else str(last).strip()
        if not text and not getattr(last, "find", lambda *a, **k: None)("img"):
            last.extract()
        elif DOMAIN_ONLY.match(text):
            last.extract()
        else:
            return


def clean_chapter_html(html: str) -> str:
    """Drop scripts, ads-style widgets and styling so the text reads the same everywhere."""
    soup = BeautifulSoup(html or "", "lxml")
    for tag in soup.find_all(REMOVED_TAGS):
        tag.decompose()
    top = soup.body.find(True, recursive=False) if soup.body else None
    for tag in soup.find_all(True):
        if tag is not top and not getattr(tag, "decomposed", False) and _is_junk_block(tag):
            tag.decompose()
    _strip_trailing_noise(soup)
    for tag in soup.find_all(True):
        tag.attrs = {name: value for name, value in tag.attrs.items() if name in KEPT_ATTRIBUTES}
    for paragraph in soup.find_all("p"):
        if not paragraph.get_text(strip=True) and not paragraph.find("img"):
            paragraph.decompose()
    body = soup.body
    return body.decode_contents().strip() if body else soup.decode_contents().strip()


def with_heading(title: str, html: str) -> str:
    """Put the chapter title first unless the text already starts with it."""
    wanted = normalize_content_text(title).casefold()
    start = normalize_content_text(BeautifulSoup(html, "lxml").get_text(" ")).casefold()[:300]
    if wanted and wanted in start:
        return html
    return f"<h2>{html_lib.escape(title)}</h2>\n{html}"


def render_chapter_document(title: str, html: str) -> str:
    """A full page showing a chapter the way the EPUB will style it."""
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<style>{EPUB_CSS}body{{max-width:36rem;margin:2rem auto;padding:0 1rem;}}</style>"
        f"</head><body>{with_heading(title, html)}</body></html>"
    )


# --- Index pagination --------------------------------------------------------


def build_page_url(base_url: str, pattern: str, page_num: int) -> str:
    """Return the chapter-list URL for *page_num* following a ``page={n}`` / ``trang-{n}`` pattern."""
    parsed = urlparse(base_url)
    params = parse_qs(parsed.query)
    page_param = next((key for key in params if "page" in key.lower()), None)
    pattern = (pattern or "").strip()

    is_query_pattern = "{n}" in pattern and "=" in pattern.lstrip("?") and "/" not in pattern.lstrip("?").split("=", 1)[0]
    if is_query_pattern and not page_param:
        page_param = pattern.lstrip("?").split("=", 1)[0].strip()

    if page_param:
        page_params = dict(params)
        page_params[page_param] = [str(page_num)]
        return urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, urlencode(page_params, doseq=True), ""))

    if "{n}" not in pattern:
        return base_url

    # Strip an existing /trang-N/ from the starting URL so any list page can be the start.
    clean_pattern = pattern.strip("/")
    pattern_regex = re.escape(clean_pattern).replace(r"\{n\}", r"\d+")
    path_without_slashes = parsed.path.strip("/")
    match = re.match(rf"^(.*?)/?{pattern_regex}$", path_without_slashes)
    if match:
        parent = match.group(1).strip("/")
        root_path = f"/{parent}/" if parent else "/"
    else:
        root_path = parsed.path or "/"
        if not root_path.endswith("/"):
            root_path += "/"

    if page_num == 1:
        target_path = root_path
    else:
        target_path = f"{root_path}{pattern.format(n=page_num).strip('/')}/"
    return urlunparse((parsed.scheme, parsed.netloc, target_path, parsed.params, parsed.query, ""))


# --- EPUB --------------------------------------------------------------------


def write_epub_atomically(output: str, book) -> None:
    """Write an EPUB completely before replacing the previous export file."""
    target = os.path.abspath(output)
    directory = os.path.dirname(target)
    temporary = os.path.join(directory, f".{uuid.uuid4().hex}.epub.tmp")
    try:
        epub.write_epub(temporary, book, {"raise_exceptions": True})
        os.replace(temporary, target)
    except OSError as exc:
        try:
            if os.path.exists(temporary):
                os.remove(temporary)
        except OSError:
            pass
        raise RuntimeError(
            f"No se pudo guardar '{target}'. Cierra el programa que tenga abierto el EPUB y reintenta. ({exc})"
        ) from exc


def normalize_cover(raw: bytes, max_side: int = COVER_MAX_SIDE) -> bytes | None:
    """Turn any picture into a JPEG every e-reader understands. ``None`` if *raw* is not a usable image."""
    if not raw or len(raw) > COVER_MAX_BYTES:
        return None
    try:
        image = Image.open(io.BytesIO(raw))
        image.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None
    if min(image.size) < 50:  # tracking pixels, icons
        return None
    if image.mode in ("RGBA", "LA", "P"):
        image = image.convert("RGBA")
        flat = Image.new("RGB", image.size, "white")
        flat.paste(image, mask=image.getchannel("A"))
        image = flat
    else:
        image = image.convert("RGB")
    image.thumbnail((max_side, max_side))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=88, optimize=True)
    return out.getvalue()


def title_page_html(title: str, author: str, site_name: str, source_url: str) -> str:
    source = " · ".join(part for part in (site_name, source_url) if part)
    parts = [f"<h1>{html_lib.escape(title)}</h1>"]
    if author:
        parts.append(f"<p class='author'>{html_lib.escape(author)}</p>")
    if source:
        parts.append(f"<p class='source'>{html_lib.escape(source)}</p>")
    return "<div class='title-page'>" + "".join(parts) + "</div>"


def create_epub(
    book_title: str,
    author: str,
    language: str,
    chapters: list[tuple[str, str]],
    output: str,
    cover: bytes | None = None,
    site_name: str = "",
    source_url: str = "",
) -> None:
    """Write *chapters* (title, html) in the given order as one EPUB.

    *cover* is a JPEG (see ``normalize_cover``). *site_name* and *source_url* say where the novel comes from.
    """
    book = epub.EpubBook()
    book.set_identifier(str(uuid.uuid4()))
    book.set_title(book_title)
    book.set_language(language or "en")
    if author:
        book.add_author(author)
    if site_name:
        book.add_metadata("DC", "publisher", site_name)
    if source_url:
        book.add_metadata("DC", "source", source_url)

    style = epub.EpubItem(uid="style", file_name="style/default.css", media_type="text/css", content=EPUB_CSS.encode("utf-8"))
    book.add_item(style)

    front = []
    if cover:
        book.set_cover("cover.jpg", cover)
        front.append("cover")
    if site_name or source_url:
        title_page = epub.EpubHtml(title=book_title, file_name="title.xhtml", lang=language or "en")
        title_page.content = title_page_html(book_title, author, site_name, source_url)
        title_page.add_item(style)
        book.add_item(title_page)
        front.append(title_page)

    epub_chapters = []
    for index, (title, html) in enumerate(chapters, start=1):
        chapter = epub.EpubHtml(title=title, file_name=f"chapter_{index:05d}.xhtml", lang=language or "en")
        chapter.content = with_heading(title, html)
        chapter.add_item(style)
        book.add_item(chapter)
        epub_chapters.append(chapter)

    book.toc = epub_chapters
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = [*front, "nav", *epub_chapters]

    write_epub_atomically(output, book)
