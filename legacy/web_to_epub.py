import argparse
import asyncio
import html as html_lib
import os
import re
import statistics
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin, urlparse, parse_qs, urlencode, urldefrag, urlunparse

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import requests
from bs4 import BeautifulSoup
from ebooklib import epub
from playwright_stealth import Stealth

BROWSER_PROFILE_DIR = os.path.join(os.path.dirname(__file__), "browser_profile")
INITIAL_CONTENT_MIN_CHARS = 500
CONTENT_LENGTH_RATIO = 0.25
CONTENT_WAIT_TIMEOUT_MS = 30_000
CHAPTER_FETCH_ATTEMPTS = 3
LOADING_TEXT_MARKERS = (
    "waiting for content to load",
    "đang tải",
    "bat javascript",
    "bật javascript",
)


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


def selected_content_text(html: str, selector: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    return normalize_content_text(" ".join(element.get_text(" ", strip=True) for element in soup.select(selector)))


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


def page_selected_content_text(page, selector: str) -> str:
    """Read selected text from normal DOM or a site's exposed Shadow DOM bridge."""
    shadow_content = page.evaluate(SHADOW_CONTENT_SCRIPT, selector) if hasattr(page, "evaluate") else None
    if shadow_content is not None:
        return normalize_content_text(shadow_content.get("text", ""))
    if not hasattr(page, "locator"):
        return selected_content_text(page.content(), selector)

    texts = page.locator(selector).all_inner_texts()
    return normalize_content_text(" ".join(texts))


async def async_page_selected_content_text(page, selector: str) -> str:
    """Async counterpart of page_selected_content_text."""
    shadow_content = await page.evaluate(SHADOW_CONTENT_SCRIPT, selector) if hasattr(page, "evaluate") else None
    if shadow_content is not None:
        return normalize_content_text(shadow_content.get("text", ""))

    texts = await page.locator(selector).all_inner_texts()
    return normalize_content_text(" ".join(texts))


def extract_page_content(page, selector: str, base_url: str) -> tuple[str, str]:
    """Extract normal DOM content or content rendered in a closed Shadow DOM."""
    html = page.content()
    shadow_content = page.evaluate(SHADOW_CONTENT_SCRIPT, selector) if hasattr(page, "evaluate") else None
    if shadow_content is None:
        return extract_content(html, selector, base_url)

    page_soup = BeautifulSoup(html, "lxml")
    title_tag = page_soup.find("title")
    title = title_tag.get_text(strip=True) if title_tag else "Untitled"
    wrapped_shadow_html = f"<div id='__wte_shadow_content'>{shadow_content.get('html', '')}</div>"
    _, content = extract_content(wrapped_shadow_html, "#__wte_shadow_content", base_url)
    return title, content


async def async_extract_page_content(page, selector: str, base_url: str) -> tuple[str, str]:
    """Async counterpart of extract_page_content."""
    html = await page.content()
    shadow_content = await page.evaluate(SHADOW_CONTENT_SCRIPT, selector) if hasattr(page, "evaluate") else None
    if shadow_content is None:
        return extract_content(html, selector, base_url)

    page_soup = BeautifulSoup(html, "lxml")
    title_tag = page_soup.find("title")
    title = title_tag.get_text(strip=True) if title_tag else "Untitled"
    wrapped_shadow_html = f"<div id='__wte_shadow_content'>{shadow_content.get('html', '')}</div>"
    _, content = extract_content(wrapped_shadow_html, "#__wte_shadow_content", base_url)
    return title, content


def parse_cookies(cookie_str: str, url: str) -> list[dict]:
    if not cookie_str:
        return []
    from urllib.parse import urlparse
    parsed = urlparse(url)
    domain = parsed.hostname
    cookies = []
    for pair in cookie_str.split(";"):
        pair = pair.strip()
        if "=" in pair:
            name, value = pair.split("=", 1)
            cookies.append({
                "name": name.strip(),
                "value": value.strip(),
                "domain": domain,
                "path": "/",
            })
    return cookies


def fetch_page_html(url: str, delay: float = 0, use_js: bool = False, browser_context=None, headless: bool = True, cdp_url: str = None, cookies: str = "") -> str:
    if use_js:
        if cdp_url:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                browser = p.chromium.connect_over_cdp(cdp_url)
                context = browser.contexts[0] if browser.contexts else browser.new_context()
                page = context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                try:
                    page.wait_for_load_state("networkidle", timeout=10000)
                except:
                    pass
                if delay > 0:
                    time.sleep(delay)
                html = page.content()
                page.close()
                return html
        else:
            from patchright.sync_api import sync_playwright
            os.makedirs(BROWSER_PROFILE_DIR, exist_ok=True)
            with sync_playwright() as p:
                context = p.chromium.launch_persistent_context(
                    BROWSER_PROFILE_DIR,
                    headless=headless,
                    viewport={"width": 1920, "height": 1080},
                )
                if cookies:
                    parsed_cookies = parse_cookies(cookies, url)
                    if parsed_cookies:
                        context.add_cookies(parsed_cookies)
                page = context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                try:
                    page.wait_for_load_state("networkidle", timeout=10000)
                except:
                    pass
                if delay > 0:
                    print(f"Waiting {delay}s for JS content...")
                    time.sleep(delay)
                html = page.content()
                page.close()
                context.close()
            return html
    else:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        }
        if cookies:
            headers["Cookie"] = cookies
        resp = requests.get(url, headers=headers, timeout=30)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding
        if delay > 0:
            print(f"Waiting {delay}s...")
            time.sleep(delay)
            resp = requests.get(url, headers=headers, timeout=30)
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding
        return resp.text


def extract_content(html: str, selector: str, base_url: str) -> tuple[str, str]:
    soup = BeautifulSoup(html, "lxml")
    title_tag = soup.find("title")
    title = title_tag.get_text(strip=True) if title_tag else "Untitled"
    elements = soup.select(selector)
    if not elements:
        print(f"Warning: selector '{selector}' matched 0 elements", file=sys.stderr)
        return title, "<p>No content found.</p>"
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


def download_image(url: str) -> bytes | None:
    try:
        resp = requests.get(url, timeout=15)
        resp.raise_for_status()
        return resp.content
    except Exception:
        return None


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
            f"Could not replace '{target}'. Close any app that has the EPUB open, then retry. ({exc})"
        ) from exc


def create_epub_single(title: str, html_content: str, base_url: str, output: str):
    book = epub.EpubBook()
    book.set_identifier(str(uuid.uuid4()))
    book.set_title(title)
    book.set_language("en")
    book.add_author("WebNovelCrawler")

    soup = BeautifulSoup(html_content, "lxml")
    images = soup.find_all("img")
    for i, img in enumerate(images):
        src = img.get("src", "")
        if not src or not src.startswith("http"):
            continue
        ext = os.path.splitext(src.split("?")[0])[1] or ".jpg"
        fname = f"images/img_{i}{ext}"
        data = download_image(src)
        if data:
            book.add_item(epub.EpubItem(uid=f"img_{i}", file_name=fname, media_type=f"image/{ext.lstrip('.')}", content=data))
            img["src"] = fname

    style = epub.EpubItem(
        uid="style",
        file_name="style/default.css",
        media_type="text/css",
        content=b"body { font-family: serif; line-height: 1.6; } img { max-width: 100%; }",
    )
    book.add_item(style)

    chapter = epub.EpubHtml(title=title, file_name="chapter_1.xhtml", lang="en")
    chapter.content = f"<html><head><link rel='stylesheet' href='style/default.css'/></head><body>{str(soup)}</body></html>"
    book.add_item(chapter)

    book.toc = [chapter]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", chapter]

    write_epub_atomically(output, book)
    print(f"Saved: {output}")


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
    return "challenges.cloudflare.com" in html and len(normalized_body) < 1000


def get_all_pagination_pages(
    base_url: str,
    use_js: bool = False,
    max_pages: int = 0,
    browser_context=None,
    chapter_list_selector: str = 'a[href*="chuong="]',
    cookies: str = "",
    pagination_pattern: str = "",
) -> list[tuple[str, str]]:
    """Load all chapter-list pages for query and path-based pagination schemes."""
    parsed = urlparse(base_url)
    params = parse_qs(parsed.query)
    page_param = next((key for key in params if "page" in key.lower()), None)
    pattern = (pagination_pattern or "").strip()

    # A configured query pattern can be used even when the starting URL has no
    # ?page=... parameter. Path patterns such as trang-{n} are handled below.
    query_pattern_key = None
    if not page_param and "{n}" in pattern:
        pattern_query = pattern.lstrip("?")
        if "=" in pattern_query and "/" not in pattern_query.split("=", 1)[0]:
            query_pattern_key = pattern_query.split("=", 1)[0].strip()
            page_param = query_pattern_key

    req_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    if cookies:
        req_headers["Cookie"] = cookies

    stealth = Stealth() if use_js else None

    def page_url(page_num: int) -> str:
        if page_param:
            page_params = dict(params)
            page_params[page_param] = [str(page_num)]
            return urlunparse(
                (
                    parsed.scheme,
                    parsed.netloc,
                    parsed.path,
                    parsed.params,
                    urlencode(page_params, doseq=True),
                    "",
                )
            )

        if not pattern or "{n}" not in pattern:
            return base_url

        formatted = pattern.format(n=page_num)
        if pattern.startswith("?") or ("=" in pattern and "/" not in pattern.split("=", 1)[0]):
            query_params = dict(params)
            key = pattern.lstrip("?").split("=", 1)[0].strip()
            query_params[key] = [str(page_num)]
            return urlunparse(
                (
                    parsed.scheme,
                    parsed.netloc,
                    parsed.path,
                    parsed.params,
                    urlencode(query_params, doseq=True),
                    "",
                )
            )

        # Strip an existing /trang-N/ (or equivalent) from the starting URL
        # so Crawl All can be started while the browser is on any list page.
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

        page_path = formatted.strip("/")
        if page_num == 1:
            target_path = root_path
        else:
            target_path = f"{root_path}{page_path}/"
        return urlunparse(
            (parsed.scheme, parsed.netloc, target_path, parsed.params, parsed.query, "")
        )

    def load_html(url: str) -> str:
        if not use_js:
            response = requests.get(url, headers=req_headers, timeout=30)
            if response.status_code != 200:
                return ""
            html = response.text
        elif browser_context:
            page = browser_context.new_page()
            try:
                stealth.apply_stealth_sync(page)
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                try:
                    page.wait_for_load_state("networkidle", timeout=10000)
                except Exception:
                    pass
                html = page.content()
            finally:
                page.close()
        else:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                context = browser.new_context()
                page = context.new_page()
                try:
                    stealth.apply_stealth_sync(page)
                    page.goto(url, wait_until="domcontentloaded", timeout=60000)
                    try:
                        page.wait_for_load_state("networkidle", timeout=10000)
                    except Exception:
                        pass
                    html = page.content()
                finally:
                    browser.close()

        if is_cloudflare_challenge(html, chapter_list_selector):
            raise RuntimeError(
                f"Cloudflare blocking at {url}; open the page in the connected browser first"
            )
        return html

    has_pagination = bool(page_param or (pattern and "{n}" in pattern))
    if not has_pagination:
        print(f"  No pagination pattern, fetching single page: {base_url}", flush=True)
        html = load_html(base_url)
        print(f"  Returning 1 page", flush=True)
        return [(base_url, html)]

    pages = []
    page_num = 1
    empty_pages = 0
    seen_page_signatures = set()
    while True:
        if max_pages > 0 and len(pages) >= max_pages:
            print(f"  Reached max pages limit ({max_pages})", flush=True)
            break

        new_url = page_url(page_num)
        print(f"  Checking page {page_num}: {new_url}", flush=True)
        html = load_html(new_url)
        soup = BeautifulSoup(html, "lxml")
        chapter_links = soup.select(chapter_list_selector)
        page_signature = tuple(
            urljoin(new_url, link.get("href", ""))
            for link in chapter_links
            if link.get("href")
        )
        if page_signature and page_signature in seen_page_signatures:
            print(f"    Repeated chapter page detected; stopping at page {page_num}", flush=True)
            break
        if page_signature:
            seen_page_signatures.add(page_signature)
        chapter_count = len(chapter_links)
        if chapter_count == 0:
            empty_pages += 1
            if empty_pages >= 2:
                break
        else:
            empty_pages = 0
            pages.append((new_url, html))
            print(f"    Found {chapter_count} chapters", flush=True)
        page_num += 1

    return pages


def extract_chapter_links(html: str, base_url: str, chapter_list_selector: str = 'a[href*="chuong="]') -> list[tuple[str, str]]:
    soup = BeautifulSoup(html, "lxml")
    links = soup.select(chapter_list_selector)
    result = []
    seen = set()
    for a in links:
        href = a.get("href", "")
        if not href or href in seen:
            continue
        full_url = urljoin(base_url, href)
        text = a.get_text(strip=True)
        if not text:
            continue
        if not re.search(r"chương|chapter|\d+", text, re.IGNORECASE):
            continue
        seen.add(href)
        result.append((full_url, text or f"Chapter {len(result)+1}"))
    return result


def create_epub_multi(book_title: str, chapters: list[tuple[str, str, str]], output: str):
    book = epub.EpubBook()
    book.set_identifier(str(uuid.uuid4()))
    book.set_title(book_title)
    book.set_language("vi")
    book.add_author("WebNovelCrawler")

    style = epub.EpubItem(
        uid="style",
        file_name="style/default.css",
        media_type="text/css",
        content=b"body { font-family: serif; line-height: 1.6; } img { max-width: 100%; }",
    )
    book.add_item(style)

    epub_chapters = []
    for i, (ch_title, ch_html, _) in enumerate(chapters):
        ch = epub.EpubHtml(title=ch_title, file_name=f"chapter_{i+1}.xhtml", lang="vi")
        ch.content = f"<html><head><link rel='stylesheet' href='style/default.css'/></head><body>{ch_html}</body></html>"
        book.add_item(ch)
        epub_chapters.append(ch)

    book.toc = epub_chapters
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav"] + epub_chapters

    write_epub_atomically(output, book)
    print(f"Saved: {output} ({len(chapters)} chapters)")


def create_output_multi(book_title: str, chapters: list[tuple[str, str, str]], output: str, output_format: str = "epub"):
    """Write a completed crawl in the selected export format."""
    if output_format == "epub":
        create_epub_multi(book_title, chapters, output)
        return

    if output_format == "html":
        chapter_html = "\n".join(
            f"<article id='chapter-{index}'><h2>{html_lib.escape(title)}</h2>{content}</article>"
            for index, (title, content, _) in enumerate(chapters, start=1)
        )
        document = (
            "<!doctype html><html><head><meta charset='utf-8'>"
            f"<title>{html_lib.escape(book_title)}</title>"
            "<style>body{font-family:serif;line-height:1.6;max-width:52rem;margin:2rem auto;padding:0 1rem}article{margin:3rem 0}img{max-width:100%}</style>"
            f"</head><body><h1>{html_lib.escape(book_title)}</h1>{chapter_html}</body></html>"
        )
    else:
        separator = "\n\n" if output_format == "md" else "\n\n"
        chapters_text = []
        for title, content, _ in chapters:
            text = BeautifulSoup(content, "lxml").get_text("\n", strip=True)
            heading = f"## {title}" if output_format == "md" else title
            chapters_text.append(f"{heading}\n\n{text}")
        heading = f"# {book_title}\n\n" if output_format == "md" else f"{book_title}\n{'=' * len(book_title)}\n\n"
        document = heading + separator.join(chapters_text)

    with open(output, "w", encoding="utf-8") as file:
        file.write(document)
    print(f"Saved: {output} ({len(chapters)} chapters)")


def fetch_chapter(ch_url: str, ch_name: str, content_selector: str, delay: float, use_js: bool, browser_context=None, cookies: str = "") -> tuple[str, str, str]:
    html = fetch_page_html(ch_url, delay=delay, use_js=use_js, browser_context=browser_context, cookies=cookies)
    title, content = extract_content(html, content_selector, ch_url)
    return (ch_name, content, ch_url, title)


def wait_for_valid_page_content(page, content_selector: str, validated_lengths: list[int], timeout_ms: int = CONTENT_WAIT_TIMEOUT_MS):
    """Poll the selected content until it passes the generic chapter validator."""
    deadline = time.monotonic() + (timeout_ms / 1000)
    last_reason = "content selector not found"
    last_count = 0
    required_minimum = content_minimum(validated_lengths)

    while time.monotonic() < deadline:
        try:
            text = page_selected_content_text(page, content_selector)
            valid, reason, count, required_minimum = validate_content_text(text, validated_lengths)
            last_reason, last_count = reason, count
            if valid:
                return True, "", count, required_minimum
        except Exception:
            last_reason = "content selector not found"

        page.wait_for_timeout(500)

    return False, last_reason, last_count, required_minimum


async def wait_for_minimum_content_length_async(page, content_selector: str, validated_lengths: list[int], timeout_ms: int = CONTENT_WAIT_TIMEOUT_MS):
    """Wait only for enough selected chapter text; do not inspect loading phrases."""
    deadline = time.monotonic() + (timeout_ms / 1000)
    last_reason = "content selector not found"
    last_count = 0
    required_minimum = content_minimum(validated_lengths)

    while time.monotonic() < deadline:
        try:
            text = await async_page_selected_content_text(page, content_selector)
            last_count = len(text)
            required_minimum = content_minimum(validated_lengths)
            if last_count >= required_minimum:
                return True, "", last_count, required_minimum
            last_reason = "content shorter than required minimum"
        except Exception:
            last_reason = "content selector not found"

        await page.wait_for_timeout(500)

    return False, last_reason, last_count, required_minimum


def fetch_js_chapter_with_retry(page, ch_url: str, ch_name: str, content_selector: str, delay: float, validated_lengths: list[int], max_attempts: int = CHAPTER_FETCH_ATTEMPTS):
    """Load a chapter until its content is valid, retrying pages stuck in loading state."""
    last_reason = "unknown error"
    last_count = 0
    required_minimum = content_minimum(validated_lengths)

    for attempt in range(1, max_attempts + 1):
        try:
            page.goto(ch_url, wait_until="domcontentloaded", timeout=60000)
            html_check = page.content()
            if is_cloudflare_challenge(html_check, content_selector):
                print("  ⚠️  Cloudflare detected, waiting for network idle...", flush=True)
                page.goto(ch_url, wait_until="networkidle", timeout=60000)

            if delay > 0:
                page.wait_for_timeout(delay * 1000)

            valid, reason, count, required_minimum = wait_for_valid_page_content(
                page, content_selector, validated_lengths
            )
            last_reason, last_count = reason, count
            if valid:
                extracted_text = page_selected_content_text(page, content_selector)
                valid, reason, count, required_minimum = validate_content_text(extracted_text, validated_lengths)
                last_reason, last_count = reason, count
                if valid:
                    title, content = extract_page_content(page, content_selector, ch_url)
                    validated_lengths.append(count)
                    return (ch_name, content, ch_url, title), None
        except Exception as exc:
            last_reason = str(exc)

        if attempt < max_attempts:
            print(f"  Retry {attempt}/{max_attempts - 1}: {last_reason}", flush=True)

    return None, {
        "name": ch_name,
        "url": ch_url,
        "reason": last_reason,
        "character_count": last_count,
        "required_minimum": required_minimum,
        "attempts": max_attempts,
    }


def find_open_chapter_page(browser, chapter_url: str):
    """Return the CDP page already displaying *chapter_url*, if one exists."""
    target_url = urldefrag(chapter_url)[0]
    for context in browser.contexts:
        for page in context.pages:
            if urldefrag(page.url)[0] == target_url:
                return page
    return None


def extract_open_js_chapter(page, ch_url: str, ch_name: str, content_selector: str, delay: float):
    """Extract a chapter from its already-loaded reader tab without navigating it."""
    if delay > 0:
        page.wait_for_timeout(delay * 1000)

    valid, reason, count, required_minimum = wait_for_valid_page_content(
        page, content_selector, []
    )
    if not valid:
        return None, {
            "name": ch_name,
            "url": ch_url,
            "reason": reason,
            "character_count": count,
            "required_minimum": required_minimum,
            "attempts": 1,
        }

    title, content = extract_page_content(page, content_selector, ch_url)
    return (ch_name, content, ch_url, title), None


def crawl_current_chapter(url: str, content_selector: str, output: str, delay: float = 0, use_js: bool = False, headless: bool = True, cdp_url: str = None, cookies: str = "", output_format: str = "epub"):
    """Create a one-chapter export from a chapter URL without discovering chapter links."""
    if not use_js:
        html = fetch_page_html(url, delay=delay, use_js=False, cookies=cookies)
        title, content = extract_content(html, content_selector, url)
        if output_format == "epub":
            create_epub_single(title, content, url, output)
        else:
            create_output_multi(title, [(title, content, url)], output, output_format)
        return []

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = None
        context = None
        page = None
        owns_page = False
        try:
            if cdp_url:
                browser = p.chromium.connect_over_cdp(cdp_url)
                context = browser.contexts[0] if browser.contexts else browser.new_context()
            else:
                os.makedirs(BROWSER_PROFILE_DIR, exist_ok=True)
                context = p.chromium.launch_persistent_context(
                    BROWSER_PROFILE_DIR,
                    headless=headless,
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    viewport={"width": 1920, "height": 1080},
                )

            if cookies:
                parsed_cookies = parse_cookies(cookies, url)
                if parsed_cookies:
                    context.add_cookies(parsed_cookies)

            if cdp_url:
                page = find_open_chapter_page(browser, url)
                if page:
                    result, skipped = extract_open_js_chapter(
                        page, url, "Current chapter", content_selector, delay
                    )
                else:
                    # A manually entered URL may not be open in the connected browser.
                    page = context.new_page()
                    owns_page = True
                    Stealth().apply_stealth_sync(page)
                    page.route("**/*.{png,jpg,jpeg,gif,svg,webp,ico,woff,woff2,ttf,eot}", lambda route: route.abort())
                    result, skipped = fetch_js_chapter_with_retry(
                        page, url, "Current chapter", content_selector, delay, []
                    )
            else:
                page = context.new_page()
                owns_page = True
                Stealth().apply_stealth_sync(page)
                page.route("**/*.{png,jpg,jpeg,gif,svg,webp,ico,woff,woff2,ttf,eot}", lambda route: route.abort())
                result, skipped = fetch_js_chapter_with_retry(
                    page, url, "Current chapter", content_selector, delay, []
                )
            if skipped:
                raise RuntimeError(
                    f"Current chapter was not ready after {skipped['attempts']} attempts: {skipped['reason']}"
                )

            _, content, _, title = result
            if output_format == "epub":
                create_epub_single(title, content, url, output)
            else:
                create_output_multi(title, [(title, content, url)], output, output_format)
            return []
        finally:
            if page and owns_page:
                page.close()
            if cdp_url and browser:
                # This browser belongs to the user. Leaving the Playwright context
                # detaches the CDP client without closing Chrome or its tabs.
                pass
            elif context:
                context.close()


def retry_queued_chapters(chapters: list[dict], content_selector: str, delay: float, use_js: bool, headless: bool = True, cdp_url: str = None, cookies: str = ""):
    """Retry queued chapter URLs and return recovered results keyed by their original order."""
    recovered = {}
    still_failed = []

    if not use_js:
        for chapter in chapters:
            try:
                html = fetch_page_html(chapter["url"], delay=delay, use_js=False, cookies=cookies)
                title, content = extract_content(html, content_selector, chapter["url"])
                recovered[chapter["index"]] = (chapter["name"], content, chapter["url"], title)
            except Exception as exc:
                failed = dict(chapter)
                failed.update({"reason": str(exc), "attempts": 1})
                still_failed.append(failed)
        return recovered, still_failed

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = None
        context = None
        page = None
        try:
            if cdp_url:
                browser = p.chromium.connect_over_cdp(cdp_url)
                context = browser.contexts[0] if browser.contexts else browser.new_context()
            else:
                os.makedirs(BROWSER_PROFILE_DIR, exist_ok=True)
                context = p.chromium.launch_persistent_context(
                    BROWSER_PROFILE_DIR,
                    headless=headless,
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    viewport={"width": 1920, "height": 1080},
                )
            if cookies:
                parsed_cookies = parse_cookies(cookies, chapters[0]["url"])
                if parsed_cookies:
                    context.add_cookies(parsed_cookies)

            page = context.new_page()
            Stealth().apply_stealth_sync(page)
            page.route("**/*.{png,jpg,jpeg,gif,svg,webp,ico,woff,woff2,ttf,eot}", lambda route: route.abort())
            validated_lengths = []
            for chapter in chapters:
                result, failed = fetch_js_chapter_with_retry(
                    page, chapter["url"], chapter["name"], content_selector, delay, validated_lengths
                )
                if result:
                    recovered[chapter["index"]] = result
                else:
                    failed["index"] = chapter["index"]
                    still_failed.append(failed)
            return recovered, still_failed
        finally:
            if page:
                page.close()
            if cdp_url and browser:
                # Do not close the user-owned Chrome instance connected through CDP.
                pass
            elif context:
                context.close()


async def fetch_async_js_chapter(page, ch_url: str, ch_name: str, content_selector: str, delay: float, validated_lengths: list[int]):
    """Load one CDP chapter and reject loading placeholders or short content."""
    try:
        await page.goto(ch_url, wait_until="domcontentloaded", timeout=60000)
        html_check = await page.content()
        if is_cloudflare_challenge(html_check, content_selector):
            print("  ⚠️  Cloudflare detected, using networkidle...", flush=True)
            await page.goto(ch_url, wait_until="networkidle", timeout=60000)
        if delay > 0:
            await page.wait_for_timeout(delay * 1000)

        valid, reason, count, required_minimum = await wait_for_minimum_content_length_async(
            page, content_selector, validated_lengths
        )
        if not valid:
            return None, {
                "name": ch_name, "url": ch_url, "reason": reason,
                "character_count": count, "required_minimum": required_minimum,
                "attempts": 1,
            }

        extracted_text = await async_page_selected_content_text(page, content_selector)
        count = len(normalize_content_text(extracted_text))
        required_minimum = content_minimum(validated_lengths)
        if count < required_minimum:
            return None, {
                "name": ch_name, "url": ch_url, "reason": "content shorter than required minimum",
                "character_count": count, "required_minimum": required_minimum,
                "attempts": 1,
            }

        title, content = await async_extract_page_content(page, content_selector, ch_url)
        validated_lengths.append(count)
        return (ch_name, content, ch_url, title), None
    except Exception as exc:
        return None, {
            "name": ch_name, "url": ch_url, "reason": str(exc),
            "character_count": 0, "required_minimum": content_minimum(validated_lengths),
            "attempts": 1,
        }


async def fetch_cdp_chapter_pool(cdp_url: str, chapters: list[tuple[str, str]], content_selector: str, delay: float, max_workers: int, progress_callback=None, chapter_callback=None):
    """Fetch chapters concurrently through one CDP connection and a small tab pool."""
    from playwright.async_api import async_playwright

    pool_size = min(max_workers, len(chapters))
    queue = asyncio.Queue()
    for index, chapter in enumerate(chapters):
        queue.put_nowait((index, *chapter))

    results = [None] * len(chapters)
    skipped_chapters = []
    processed = 0
    validated_lengths = []
    async def abort_assets(route):
        await route.abort()

    async def worker(context):
        nonlocal processed
        page = await context.new_page()
        try:
            await Stealth().apply_stealth_async(page)
            await page.route("**/*.{png,jpg,jpeg,gif,svg,webp,ico,woff,woff2,ttf,eot}", abort_assets)
            while True:
                try:
                    index, ch_url, ch_name = queue.get_nowait()
                except asyncio.QueueEmpty:
                    break

                result, skipped = await fetch_async_js_chapter(
                    page, ch_url, ch_name, content_selector, delay, validated_lengths
                )
                if result:
                    results[index] = result
                    if chapter_callback:
                        chapter_callback(index, result)
                    outcome = "success"
                else:
                    skipped["index"] = index
                    skipped_chapters.append(skipped)
                    outcome = "skipped"

                processed += 1
                if progress_callback:
                    progress_callback(processed, len(chapters), ch_name, outcome)
                queue.task_done()
        finally:
            await page.close()

    async with async_playwright() as playwright:
        browser = await playwright.chromium.connect_over_cdp(cdp_url)
        try:
            context = browser.contexts[0] if browser.contexts else await browser.new_context()
            print(f"Fetching concurrently with {pool_size} shared CDP tabs...", flush=True)
            await asyncio.gather(*(worker(context) for _ in range(pool_size)))
        finally:
            # async_playwright() tears down the CDP client. Do not close Chrome.
            pass

    return results, skipped_chapters


def run_async_in_dedicated_thread(coroutine_factory):
    """Run async Playwright outside the event loop owned by sync Playwright."""
    outcome = {}

    def run():
        try:
            outcome["result"] = asyncio.run(coroutine_factory())
        except BaseException as exc:
            outcome["error"] = exc

    thread = threading.Thread(target=run, name="cdp-chapter-loader")
    thread.start()
    thread.join()
    if "error" in outcome:
        raise outcome["error"]
    return outcome["result"]


def crawl_mode(index_url: str, content_selector: str, output: str, delay: float, use_js: bool, max_pages: int = 0, max_workers: int = 5, chapter_list_selector: str = 'a[href*="chuong="]', headless: bool = True, cdp_url: str = None, cookies: str = "", progress_callback=None, chapter_callback=None, output_format: str = "epub", cdp_tabs: int = 3, pagination_pattern: str = ""):
    print(f"Crawling from: {index_url}", flush=True)
    print("Finding all pages...", flush=True)
    
    book_title = ""
    chapters_data = []
    skipped_chapters = []
    
    if use_js:
        from playwright.sync_api import sync_playwright
        stealth = Stealth()
        with sync_playwright() as p:
            if cdp_url:
                browser = p.chromium.connect_over_cdp(cdp_url)
                context = browser.contexts[0] if browser.contexts else browser.new_context()
            else:
                os.makedirs(BROWSER_PROFILE_DIR, exist_ok=True)
                context = p.chromium.launch_persistent_context(
                    BROWSER_PROFILE_DIR,
                    headless=headless,
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    viewport={"width": 1920, "height": 1080},
                )
            
            if cookies:
                parsed_cookies = parse_cookies(cookies, index_url)
                if parsed_cookies:
                    context.add_cookies(parsed_cookies)
                    print(f"Injected {len(parsed_cookies)} cookies", flush=True)
            
            pages = get_all_pagination_pages(
                index_url,
                use_js=True,
                max_pages=max_pages,
                browser_context=context,
                chapter_list_selector=chapter_list_selector,
                cookies=cookies,
                pagination_pattern=pagination_pattern,
            )
            print(f"Found {len(pages)} pages", flush=True)
            
            all_chapters = []
            for page_url, html in pages:
                # Check for Cloudflare block
                if is_cloudflare_challenge(html, chapter_list_selector):
                    print(f"ERROR: Cloudflare is blocking the request!", flush=True)
                    print(f"Please visit {page_url} in your browser first to pass Cloudflare verification.", flush=True)
                    print(f"Then try again.", flush=True)
                    raise Exception("Cloudflare blocking - please visit the page in browser first")
                
                links = extract_chapter_links(html, page_url, chapter_list_selector)
                all_chapters.extend(links)
                print(f"  {page_url}: {len(links)} chapters", flush=True)
            
            print(f"\nTotal chapters to download: {len(all_chapters)}", flush=True)
            if not all_chapters:
                raise RuntimeError("No chapter links found")

            if cdp_url:
                # The synchronous connection above was only used to discover links.
                # Disconnect before the one shared async CDP session loads chapters.
                # Do not call Browser.close(): the connected Chrome is user-owned.
                browser = None
                results, cdp_skipped = run_async_in_dedicated_thread(
                    lambda: fetch_cdp_chapter_pool(
                        cdp_url, all_chapters, content_selector, delay, cdp_tabs,
                        progress_callback=progress_callback, chapter_callback=chapter_callback,
                    )
                )
                skipped_chapters.extend(cdp_skipped)
            else:
                pool_size = min(max_workers, len(all_chapters))
                print(f"Fetching with pool of {pool_size} pages...", flush=True)
                pool = []
                for _ in range(pool_size):
                    page = context.new_page()
                    stealth.apply_stealth_sync(page)
                    page.route("**/*.{png,jpg,jpeg,gif,svg,webp,ico,woff,woff2,ttf,eot}", lambda route: route.abort())
                    pool.append(page)

                results = [None] * len(all_chapters)
                try:
                    for batch_start in range(0, len(all_chapters), pool_size):
                        batch = all_chapters[batch_start:batch_start + pool_size]
                        for offset, (page, (ch_url, ch_name)) in enumerate(zip(pool, batch)):
                            index = batch_start + offset
                            try:
                                page.goto(ch_url, wait_until="domcontentloaded", timeout=60000)
                                html_check = page.content()
                                if is_cloudflare_challenge(html_check, content_selector):
                                    print("  ⚠️  Cloudflare detected, using networkidle...", flush=True)
                                    page.goto(ch_url, wait_until="networkidle", timeout=60000)
                                else:
                                    try:
                                        page.wait_for_selector(content_selector, state="attached", timeout=10000)
                                        page.wait_for_function(
                                            """selector => {
                                                const el = document.querySelector(selector);
                                                if (!el) return false;
                                                const text = el.innerText.trim();
                                                return text.length > 100 && !text.includes('Đang tải') && !text.includes('bật JavaScript');
                                            }""",
                                            arg=content_selector,
                                            timeout=15000,
                                        )
                                    except Exception:
                                        page.wait_for_timeout(2000)
                                if delay > 0:
                                    page.wait_for_timeout(delay * 1000)

                                title, content = extract_page_content(page, content_selector, ch_url)
                                result = (ch_name, content, ch_url, title)
                                results[index] = result
                                if chapter_callback:
                                    chapter_callback(index, result)
                                outcome = "success"
                            except Exception as exc:
                                skipped_chapters.append({
                                    "name": ch_name, "url": ch_url, "reason": str(exc),
                                    "character_count": 0, "required_minimum": 0,
                                    "attempts": 1, "index": index,
                                })
                                outcome = "skipped"
                            if progress_callback:
                                progress_callback(index + 1, len(all_chapters), ch_name, outcome)
                finally:
                    for page in pool:
                        page.close()
                context.close()
            
            for result in results:
                if result is None:
                    continue
                ch_name, content, ch_url, title = result
                chapters_data.append((ch_name, content, ch_url))
                if len(chapters_data) == 1:
                    book_title = title
    else:
        pages = get_all_pagination_pages(
            index_url,
            use_js=False,
            max_pages=max_pages,
            chapter_list_selector=chapter_list_selector,
            cookies=cookies,
            pagination_pattern=pagination_pattern,
        )
        print(f"Found {len(pages)} pages", flush=True)
        
        all_chapters = []
        for page_url, html in pages:
            links = extract_chapter_links(html, page_url, chapter_list_selector)
            all_chapters.extend(links)
            print(f"  {page_url}: {len(links)} chapters", flush=True)
        
        print(f"\nTotal chapters to download: {len(all_chapters)}", flush=True)
        print(f"Fetching with {max_workers} threads...", flush=True)
        
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(fetch_chapter, ch_url, ch_name, content_selector, delay, False, cookies=cookies): (i, ch_url, ch_name) 
                      for i, (ch_url, ch_name) in enumerate(all_chapters)}
            
            results = [None] * len(all_chapters)
            for future in as_completed(futures):
                i, ch_url, ch_name = futures[future]
                try:
                    ch_name, content, ch_url, title = future.result()
                    results[i] = (ch_name, content, ch_url, title)
                    if chapter_callback:
                        chapter_callback(i, results[i])
                    if progress_callback:
                        processed = sum(1 for result in results if result is not None) + len(skipped_chapters)
                        progress_callback(processed, len(all_chapters), ch_name, "success")
                    else:
                        print(f"[{i+1}/{len(all_chapters)}] {ch_name}", flush=True)
                except Exception as e:
                    print(f"[{i+1}/{len(all_chapters)}] Error: {ch_name} - {e}", flush=True)
                    skipped_chapters.append({
                        "name": ch_name,
                        "url": ch_url,
                        "reason": str(e),
                        "character_count": 0,
                        "required_minimum": 0,
                        "attempts": 1,
                        "index": i,
                    })
                    if progress_callback:
                        processed = sum(1 for result in results if result is not None) + len(skipped_chapters)
                        progress_callback(processed, len(all_chapters), ch_name, "skipped")
            
            for result in results:
                if result is None:
                    continue
                ch_name, content, ch_url, title = result
                chapters_data.append((ch_name, content, ch_url))
                if len(chapters_data) == 1:
                    book_title = title
    
    if not chapters_data:
        raise RuntimeError("No chapters contained valid content; no EPUB was created")

    skipped_chapters.sort(key=lambda chapter: chapter.get("index", -1))
    output = output or f"{book_title.replace(' ', '_')[:50]}.epub"
    create_output_multi(book_title, chapters_data, output, output_format)
    return skipped_chapters


def main():
    parser = argparse.ArgumentParser(description="Convert web page(s) to EPUB")
    parser.add_argument("url", help="URL of the web page or index page")
    parser.add_argument("selector", help="CSS selector for content element")
    parser.add_argument("-o", "--output", default=None, help="Output EPUB file path")
    parser.add_argument("-d", "--delay", type=float, default=0, help="Delay in seconds before extracting content")
    parser.add_argument("--js", action="store_true", help="Use Playwright browser for JS-rendered pages")
    parser.add_argument("--crawl", action="store_true", help="Crawl mode: download all chapters from index page")
    parser.add_argument("--pages", type=int, default=0, help="Max pages to crawl (0 = all, default: 0)")
    parser.add_argument("--no-headless", action="store_true", help="Show browser window (useful for solving Cloudflare)")
    parser.add_argument("--cdp-url", type=str, default=None, help="Connect to Chrome via CDP (e.g. http://localhost:9222)")
    args = parser.parse_args()

    headless = not args.no_headless

    if args.crawl:
        crawl_mode(args.url, args.selector, args.output, args.delay, args.js, max_pages=args.pages, headless=headless, cdp_url=args.cdp_url)
    else:
        print(f"Fetching: {args.url}")
        html = fetch_page_html(args.url, args.delay, args.js, headless=headless, cdp_url=args.cdp_url)
        print(f"Extracting with selector: {args.selector}")
        title, content = extract_content(html, args.selector, args.url)
        print(f"Title: {title}")
        output = args.output or f"{title.replace(' ', '_')[:50]}.epub"
        create_epub_single(title, content, args.url, output)


if __name__ == "__main__":
    main()
