"""Sites whose chapter index is not in the page the person opens (it is loaded by script or only partly shown).

For each of them this module fetches or completes the list; everything else uses the generic detection.
"""

import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup

NUMBERED = re.compile(r"^(.*/chapter-)(\d+)(/?)$", re.I)


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").removeprefix("www.")


def parse_scribblehub_toc(html: str) -> list[dict]:
    """Chapters from the table of contents Scribble Hub returns, oldest first."""
    soup = BeautifulSoup(html, "lxml")
    items = []
    for li in soup.select("li.toc_w"):
        link = li.find("a", href=True)
        if link is None:
            continue
        order = li.get("order", "")
        items.append((int(order) if order.isdigit() else len(items), " ".join(link.get_text(" ").split()), link["href"]))
    items.sort(key=lambda item: item[0])
    return [{"title": title, "url": url} for _, title, url in items]


def complete_numbered_chapters(chapters: list[dict]) -> list[dict] | None:
    """When only the latest chapters are listed (``…/chapter-3267`` and a few before it) but the addresses are
    plain numbers, build the whole list from 1 to the highest number. ``None`` when the addresses are not like that."""
    parsed = []
    for chapter in chapters:
        match = NUMBERED.match(chapter["url"])
        if match is None:
            return None
        parsed.append((match, chapter))
    if len(parsed) < 3 or len({m.group(1) for m, _ in parsed}) != 1:
        return None
    numbers = {int(m.group(2)): c["title"] for m, c in parsed}
    highest = max(numbers)
    if highest <= len(numbers) + 5 or highest > 20000:
        return None
    prefix, tail = parsed[0][0].group(1), parsed[0][0].group(3)
    return [{"title": numbers.get(n) or f"Chapter {n}", "url": f"{prefix}{n}{tail}"} for n in range(1, highest + 1)]


SCRIBBLEHUB_TOC = """async (postId) => {
    const body = new URLSearchParams({action: 'wi_getreleases_pagination', pagenum: '-1', mypostid: postId});
    const response = await fetch('/wp-admin/admin-ajax.php', {
        method: 'POST',
        headers: {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8', 'X-Requested-With': 'XMLHttpRequest'},
        body,
    });
    return response.ok ? await response.text() : '';
}"""


async def custom_chapters(page, url: str, html: str, generic: list[dict]) -> list[dict] | None:
    """The full chapter list for sites that need special handling, or ``None`` to use the generic result.

    *page* is the novel's page already open in the browser: requests are made from inside it, so the site sees an
    ordinary visitor (a request made from outside would meet the anti-robot check again)."""
    host = host_of(url)
    if host.endswith("scribblehub.com"):
        post = BeautifulSoup(html, "lxml").find("input", id="mypostid")
        if post is None or not post.get("value", "").isdigit():
            return None
        try:
            chapters = parse_scribblehub_toc(await page.evaluate(SCRIBBLEHUB_TOC, post["value"]))
        except Exception:
            return None
        return chapters or None
    if host.endswith("freewebnovel.com"):
        return complete_numbered_chapters(generic)
    return None
