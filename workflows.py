"""The steps the app runs in the browser: analyse a novel, test chapters, pick elements, download."""

import asyncio
import base64
import time
import uuid
from urllib.parse import urldefrag

from bs4 import BeautifulSoup
from playwright_stealth import Stealth

import adapters
import jobstore
import search as novel_search
from detect import (
    chapter_list_from_click,
    check_chapters,
    content_from_click,
    detect_book_info,
    detect_chapter_list,
    detect_content_selector,
    detect_cover_url,
    detect_pagination,
    detect_site_name,
    extract_chapter_links,
)
from web_to_epub import (
    ProtectionTimeout,
    RateLimited,
    build_page_url,
    create_epub,
    fetch_chapter,
    fetch_chapter_fast,
    fetch_html_fast,
    normalize_cover,
    open_page,
    render_chapter_document,
    validate_content_text,
    clean_chapter_html,
    extract_content,
    extract_page_content,
    normalize_content_text,
    page_selected_content_text,
    wait_for_valid_content,
)

MAX_LIST_PAGES = 400
DOWNLOAD_TABS = 3
MAX_CONSECUTIVE_FAILURES = 8
FIRST_FAILURES_LIMIT = 4    # a book that has not saved a single chapter yet gives up sooner
STOP_TEXT = {
    "rate_limited": "El sitio está limitando las peticiones. Espera unos minutos y pulsa «Continuar».",
    "unreadable": "No se pudo leer el texto de los capítulos: es posible que esta novela use otra plantilla en esos capítulos. Pulsa «Analizar de nuevo» para que la app vuelva a buscar el texto, o «Continuar» si crees que fue algo puntual.",
}
PICK_TIMEOUT_SECONDS = 600
REQUEST_INTERVAL = 1.2      # seconds between page requests, shared by all tabs
LIST_PAGE_INTERVAL = 1.6    # chapter-list pages: there can be dozens, and sites cut off faster readers
MAX_INTERVAL = 30.0
RATE_LIMIT_ATTEMPTS = 8
MAX_RATE_LIMIT_STREAK = 3
ASSET_GLOB = "**/*.{png,jpg,jpeg,gif,svg,webp,ico,woff,woff2,ttf,eot}"
BLOCKED_MESSAGE = "Hay una verificación de seguridad en la ventana del navegador. Resuélvela allí y seguiré solo."

FAILURE_TEXT = {
    "loading placeholder detected": "La página seguía cargando",
    "content shorter than required minimum": "El texto estaba vacío o era demasiado corto",
    "content selector not found": "No se encontró el texto en la página",
    "rate limited": "El sitio limitó las peticiones",
}

PICKER_SCRIPT = """message => new Promise(resolve => {
    document.querySelectorAll('[data-wnc-pick]').forEach(el => el.removeAttribute('data-wnc-pick'));
    const bar = document.createElement('div');
    bar.textContent = message + '  ·  Esc para cancelar';
    bar.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:2147483647;padding:14px 20px;' +
        'background:#1f2a37;color:#fff;font:600 15px system-ui,sans-serif;text-align:center;pointer-events:none';
    const box = document.createElement('div');
    box.style.cssText = 'position:fixed;z-index:2147483646;pointer-events:none;border:2px solid #d9531e;' +
        'background:rgba(217,83,30,.14);display:none';
    document.documentElement.append(bar, box);
    const stop = e => { e.preventDefault(); e.stopPropagation(); e.stopImmediatePropagation(); };
    const move = e => {
        const r = e.target.getBoundingClientRect();
        box.style.cssText += ';display:block;left:' + r.left + 'px;top:' + r.top + 'px;width:' + r.width + 'px;height:' + r.height + 'px';
    };
    const events = ['mousedown', 'mouseup', 'pointerdown', 'pointerup', 'auxclick', 'dblclick'];
    const finish = value => {
        document.removeEventListener('mousemove', move, true);
        document.removeEventListener('click', click, true);
        document.removeEventListener('keydown', key, true);
        events.forEach(name => document.removeEventListener(name, stop, true));
        bar.remove(); box.remove();
        resolve(value);
    };
    const click = e => { stop(e); e.target.setAttribute('data-wnc-pick', '1'); finish(true); };
    const key = e => { if (e.key === 'Escape') finish(false); };
    document.addEventListener('mousemove', move, true);
    document.addEventListener('click', click, true);
    document.addEventListener('keydown', key, true);
    events.forEach(name => document.addEventListener(name, stop, true));
})"""


class UserError(Exception):
    """A problem the person can act on; the message is shown as is."""


class Task:
    def __init__(self, kind: str):
        self.id = uuid.uuid4().hex[:8]
        self.kind = kind
        self.status = "running"  # running | done | error | cancelled
        self.message = ""
        self.blocked = False
        self.done = 0
        self.total = 0
        self.failed = 0
        self.result = None
        self.error = ""
        self.future = None

    def public(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "message": self.message,
            "blocked": self.blocked,
            "done": self.done,
            "total": self.total,
            "failed": self.failed,
            "result": self.result,
            "error": self.error,
        }

    def finish(self, future) -> None:
        if future.cancelled():
            self.status = "cancelled"
        elif future.exception() is not None:
            self.status, self.error = "error", friendly_error(future.exception())
        else:
            self.status, self.result = "done", future.result()
        self.blocked = False


def friendly_error(exc: BaseException) -> str:
    text = str(exc)
    if isinstance(exc, UserError):
        return text
    if isinstance(exc, RateLimited):
        return "El sitio está limitando las peticiones. Espera unos minutos y vuelve a intentarlo."
    if isinstance(exc, ProtectionTimeout):
        return "La verificación de seguridad no se completó a tiempo. Vuelve a intentarlo y resuélvela en la ventana del navegador."
    if "ERR_NAME_NOT_RESOLVED" in text or "ERR_INTERNET_DISCONNECTED" in text or "ERR_CONNECTION" in text or "ERR_SSL" in text or "ERR_CERT" in text:
        return "No se pudo abrir la dirección. Revisa que esté bien escrita y que tengas conexión."
    if "has been closed" in text or "Target closed" in text:
        return "Se cerró la ventana del navegador. Vuelve a intentarlo y no la cierres mientras trabaja."
    return "Algo salió mal: " + (text.strip().splitlines() or ["error desconocido"])[0][:200]


def explain_failure(reason: str) -> str:
    return FAILURE_TEXT.get(reason, "No se pudo abrir el capítulo")


class Throttle:
    """Spaces page requests out and backs off, for every tab at once, when the site pushes back."""

    def __init__(self, interval: float = REQUEST_INTERVAL):
        self.base = interval
        self.interval = interval
        self.next_at = 0.0
        self.cooldown_until = 0.0
        self.hits = 0
        self.streak = 0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            start = max(now, self.next_at, self.cooldown_until)
            self.next_at = start + self.interval
        await asyncio.sleep(start - now)

    def limited(self, retry_after: float = 0) -> float:
        """Record a rate-limit answer; returns how many seconds everyone now waits."""
        self.hits += 1
        self.streak = 0
        self.interval = min(MAX_INTERVAL, self.interval * 2)
        wait = max(retry_after, min(120.0, 10.0 * 2 ** (self.hits - 1)))
        self.cooldown_until = max(self.cooldown_until, time.monotonic() + wait)
        return wait

    def succeeded(self) -> None:
        self.hits = 0
        self.streak += 1
        if self.streak >= 15:
            self.streak = 0
            self.interval = max(self.base, self.interval * 0.75)


async def with_backoff(task: "Task", throttle: Throttle, call, attempts: int = RATE_LIMIT_ATTEMPTS):
    """Run ``await call()`` at the shared pace, waiting and slowing down whenever the site rate-limits us."""
    for _ in range(attempts):
        await throttle.wait()
        try:
            result = await call()
        except RateLimited as exc:
            wait = throttle.limited(exc.retry_after)
            task.message = f"El sitio está limitando las peticiones. Espero {wait:.0f} s y sigo más despacio."
            continue
        throttle.succeeded()
        return result
    raise RateLimited()


async def new_page(context, block_assets: bool = False):
    page = await context.new_page()
    await Stealth().apply_stealth_async(page)
    if block_assets:
        await page.route(ASSET_GLOB, lambda route: route.abort())
    return page


async def load(page, task: Task, url: str, selector: str = "") -> str:
    def on_blocked():
        task.blocked = True
        task.message = BLOCKED_MESSAGE

    html = await open_page(page, url, selector=selector, on_blocked=on_blocked)
    task.blocked = False
    return html


def sample_result(index: int, title: str, ok: bool, html: str, chars: int, reason: str = "") -> dict:
    return {
        "index": index,
        "title": title,
        "ok": ok,
        "chars": chars,
        "reason": explain_failure(reason) if reason else "",
        "document": render_chapter_document(title, html) if html else "",
    }


# --- Analyse a novel -----------------------------------------------------------


async def list_page(page, task: Task, url: str, selector: str) -> str:
    """One page of a chapter index: asked for from inside the open page (light and quick), else loaded normally."""
    html = await fetch_html_fast(page, url)
    if html is not None and extract_chapter_links(BeautifulSoup(html, "lxml"), url, selector):
        return html
    return await load(page, task, url, selector)


async def collect_chapters(page, task: Task, url: str, selector: str, pattern: str, first_html: str, throttle: Throttle) -> list[dict]:
    first_soup = BeautifulSoup(first_html, "lxml")
    if not pattern:
        return extract_chapter_links(first_soup, url, selector)

    chapters, seen, signatures = [], set(), set()
    for number in range(1, MAX_LIST_PAGES + 1):
        page_url = build_page_url(url, pattern, number)
        same_page = urldefrag(page_url)[0].rstrip("/") == urldefrag(url)[0].rstrip("/")
        html = first_html if same_page else await with_backoff(task, throttle, lambda: list_page(page, task, page_url, selector))
        links = extract_chapter_links(BeautifulSoup(html, "lxml"), page_url, selector)
        signature = tuple(link["url"] for link in links)
        if not links or signature in signatures:
            break
        signatures.add(signature)
        for link in links:
            if link["url"] not in seen:
                seen.add(link["url"])
                chapters.append(link)
        task.message = f"Leyendo la lista de capítulos… página {number} · {len(chapters)} capítulos"
    return chapters


async def fetch_cover(context, cover_url: str, referer: str) -> str:
    """Download the cover (with the novel page as referer, as sites expect) and return it as a data: address."""
    if not cover_url:
        return ""
    try:
        response = await context.request.get(cover_url, headers={"Referer": referer}, timeout=20_000)
        if not response.ok:
            return ""
        jpeg = normalize_cover(await response.body(), max_side=900)
    except Exception:
        return ""
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode() if jpeg else ""


async def analyze(context, task: Task, url: str, saved: dict, list_selector: str = "", content_selector: str = "") -> dict:
    page = await new_page(context)
    try:
        task.message = "Abriendo la página…"
        html = await load(page, task, url)
        soup = BeautifulSoup(html, "lxml")
        book = detect_book_info(html)
        saved_name = saved.get("name", "")
        host_name = detect_site_name("", url)
        site_name = saved_name if saved_name and saved_name != host_name else detect_site_name(html, url)
        task.message = "Buscando la portada…"
        cover = await fetch_cover(context, detect_cover_url(html, url), url)

        selector = list_selector or saved.get("chapter_list_selector", "")
        if not selector or not extract_chapter_links(soup, url, selector):
            selector = detect_chapter_list(soup, url)
        generic = extract_chapter_links(soup, url, selector) if selector else []

        throttle = Throttle(LIST_PAGE_INTERVAL)
        pattern = ""
        chapters = [] if list_selector else (await adapters.custom_chapters(page, url, html, generic) or [])
        if chapters:
            selector = ""  # this site's index comes from its own endpoint, not from a CSS selector
            task.message = f"Leyendo la lista de capítulos… {len(chapters)} capítulos"
        else:
            if not generic:
                raise UserError(
                    "No encontré una lista de capítulos en esta página. Usa la página donde aparece el índice de la novela. "
                    "Si la web pide iniciar sesión, hazlo en la ventana del navegador y vuelve a intentarlo."
                )
            pattern = saved.get("pagination_pattern", "") if selector == saved.get("chapter_list_selector") else ""
            pattern = pattern or detect_pagination(soup, url)
            chapters = await collect_chapters(page, task, url, selector, pattern, html, throttle)
        summary = check_chapters(chapters)

        text_selector, sample, consistent = await choose_text_selector(
            page, task, throttle, chapters, [content_selector, saved.get("content_selector", "")]
        )

        return {
            "book": book,
            "site_name": site_name,
            "cover": cover,
            "chapters": chapters,
            "summary": summary,
            "chapter_list_selector": selector,
            "pagination_pattern": pattern,
            "content_selector": text_selector,
            "content_consistent": consistent,
            "sample": sample,
        }
    finally:
        await page.close()


SAMPLE_CHAPTERS = 3


def _text_in(html: str, selector: str) -> str:
    try:
        elements = BeautifulSoup(html, "lxml").select(selector)
    except Exception:
        return ""
    return normalize_content_text(" ".join(el.get_text(" ") for el in elements))


def sample_from_html(selector: str, index: int, chapter: dict, html: str) -> dict:
    valid, reason, count, _ = validate_content_text(_text_in(html, selector), [])
    content = clean_chapter_html(extract_content(html, selector, chapter["url"])[1])
    return sample_result(index, chapter["title"], valid, content, count, reason)


async def choose_text_selector(page, task: Task, throttle: "Throttle", chapters: list[dict], known: list[str]):
    """Find the CSS selector of the chapter text by looking at SEVERAL chapters (first, middle, last).

    Chapters of one novel are not always built the same way (a site changes its template over time), so a selector
    that only works on one chapter would fail on the rest. Returns ``(selector, sample, works_on_all_samples)``.
    """
    positions = sorted({0, len(chapters) // 2, len(chapters) - 1})[:SAMPLE_CHAPTERS]
    pages = []
    for number, index in enumerate(positions, start=1):
        task.message = f"Buscando el texto de los capítulos… ({number} de {len(positions)})"
        html = await with_backoff(task, throttle, lambda: load(page, task, chapters[index]["url"]))
        pages.append((index, html))

    candidates = list(dict.fromkeys(
        [s for s in known if s] + [c for c in (detect_content_selector(h) for _, h in pages) if c]
    ))

    def works(selector: str, html: str) -> bool:
        return validate_content_text(_text_in(html, selector), [])[0]

    scored = [(sum(works(c, h) for _, h in pages), -rank, c) for rank, c in enumerate(candidates)]
    best = max(scored, default=(0, 0, ""))
    if best[0] > 0:
        index, html = pages[0]
        return best[2], sample_from_html(best[2], index, chapters[index], html), best[0] == len(pages)

    # Nothing reads from the page source (the text is built by scripts): check live on the chapter left open.
    live = await find_content_selector(page, known)
    index = pages[-1][0]
    sample = await read_sample(page, live, index, chapters[index]) if live else None
    return live, sample, bool(sample and sample["ok"])


async def find_content_selector(page, known: list[str]) -> str:
    """The first known selector that yields real text on the open chapter, else a detected one."""
    for selector in dict.fromkeys(s for s in known if s):
        if (await wait_for_valid_content(page, selector, [], timeout_ms=8_000))[0]:
            return selector
    return detect_content_selector(await page.content())


async def read_sample(page, selector: str, index: int, chapter: dict) -> dict:
    content = clean_chapter_html(await extract_page_content(page, selector, chapter["url"]))
    valid, reason, count, _ = validate_content_text(await page_selected_content_text(page, selector), [])
    return sample_result(index, chapter["title"], valid, content, count, reason)


# --- Search a website's novels ----------------------------------------------------


async def search_site(context, task: Task, url: str) -> list[dict]:
    """Open a site's search (or popular) page and list the novels on it."""
    page = await new_page(context)
    try:
        task.message = "Buscando…"
        html = await load(page, task, url)
        await page.wait_for_timeout(1500)  # covers and cards that appear a moment after loading
        html = await page.content()
        return novel_search.parse_results(html, url)
    finally:
        await page.close()


# --- Test chapters ---------------------------------------------------------------


async def preview(context, task: Task, selector: str, items: list[dict]) -> list[dict]:
    page = await new_page(context, block_assets=True)
    results, validated, throttle = [], [], Throttle()
    try:
        task.total = len(items)
        for position, item in enumerate(items, start=1):
            task.message = f"Leyendo el capítulo {position} de {len(items)}…"
            ok, failure = await with_backoff(task, throttle, lambda: fetch_chapter(
                page, item["url"], selector, validated, max_attempts=1, timeout_ms=15_000,
                on_blocked=lambda: setattr(task, "message", BLOCKED_MESSAGE),
            ))
            if ok:
                results.append(sample_result(item["index"], item["title"], True, ok["html"], ok["chars"]))
            else:
                results.append(sample_result(
                    item["index"], item["title"], False, failure["html"], failure["character_count"], failure["reason"]
                ))
            task.done = position
        return results
    finally:
        await page.close()


# --- Pick an element in the browser window ----------------------------------------


async def pick(context, task: Task, kind: str, url: str) -> dict:
    page = await new_page(context)
    try:
        task.message = "Abriendo la página…"
        await load(page, task, url)
        await page.bring_to_front()
        message = (
            "Haz clic en el título de cualquier capítulo de la lista"
            if kind == "list" else "Haz clic sobre el texto del capítulo"
        )
        task.message = "Haz clic en la ventana del navegador sobre el elemento correcto."
        chosen = await asyncio.wait_for(page.evaluate(PICKER_SCRIPT, message), PICK_TIMEOUT_SECONDS)
        if not chosen:
            return {"cancelled": True}

        soup = BeautifulSoup(await page.content(), "lxml")
        clicked = soup.select_one("[data-wnc-pick]")
        if clicked is None:
            raise UserError("No pude registrar el clic. Inténtalo de nuevo.")
        selector = chapter_list_from_click(soup, clicked, url) if kind == "list" else content_from_click(soup, clicked)
        if not selector:
            raise UserError(
                "No pude reconocer esa parte de la página. Prueba a hacer clic en otro título de capítulo."
                if kind == "list" else "No pude reconocer el texto. Prueba a hacer clic en un párrafo del capítulo."
            )
        return {"selector": selector}
    finally:
        await page.close()


# --- Download ---------------------------------------------------------------------


async def run_pool(context, task: Task, job: dict, indexes: list[int]) -> str:
    """Fetch the chapters at *indexes* with a few tabs, filling job['results'] / job['failures'].

    Returns why it stopped early (``"rate_limited"`` or ``"unreadable"``), or ``""`` when it went through them all.
    """
    queue: asyncio.Queue = asyncio.Queue()
    for index in indexes:
        queue.put_nowait(index)
    task.total, task.done, task.failed = len(indexes), 0, 0
    validated = [r["chars"] for r in job["results"].values()]
    state = {"unreadable": 0, "limited": 0}
    throttle = Throttle()

    def stopped() -> str:
        if state["limited"] >= MAX_RATE_LIMIT_STREAK:
            return "rate_limited"
        if state["unreadable"] >= (MAX_CONSECUTIVE_FAILURES if job["results"] else FIRST_FAILURES_LIMIT):
            return "unreadable"
        return ""

    def on_blocked():
        task.blocked = True
        task.message = BLOCKED_MESSAGE

    async def read(page, chapter, fast):
        """The quick way (HTML asked from inside the page) when it works for this site, else the full page load."""
        url, selector = chapter["url"], job["content_selector"]
        if fast["on"] and fast["primed"]:
            got = await fetch_chapter_fast(page, url, selector, validated)
            if got is not None:
                fast["misses"] = 0
                return got, None
            fast["misses"] += 1
            if fast["misses"] >= 2:
                fast["on"] = False  # this site builds its text with scripts: stop trying the quick way
        result = await fetch_chapter(page, url, selector, validated, on_blocked=on_blocked)
        if result[0] is not None:
            fast["primed"] = True  # the tab now sits on the site, so it can ask for the next ones from there
        return result

    async def worker():
        page = await new_page(context, block_assets=True)
        fast = {"on": True, "primed": False, "misses": 0}
        try:
            while not stopped():
                try:
                    index = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                chapter = job["chapters"][index]
                task.message = chapter["title"] or f"Capítulo {index + 1}"
                try:
                    ok, failure = await with_backoff(task, throttle, lambda: read(page, chapter, fast))
                except RateLimited:
                    ok, failure = None, {"reason": "rate limited", "character_count": 0, "html": ""}
                task.blocked = False
                if ok:
                    job["results"][index] = ok
                    await asyncio.to_thread(jobstore.save_chapter, job, index, ok)
                    job["failures"].pop(index, None)
                    state["unreadable"] = state["limited"] = 0
                else:
                    job["failures"][index] = failure
                    task.failed += 1
                    key = "limited" if failure["reason"] == "rate limited" else "unreadable"
                    state[key] += 1
                task.done += 1
        finally:
            await page.close()

    await asyncio.gather(*(worker() for _ in range(min(DOWNLOAD_TABS, len(indexes)))))
    return stopped()


async def repair_selector(context, task: Task, job: dict) -> bool:
    """Make sure the saved text selector really reads the chapters still missing; if not, find it again.

    A book can have been set up from a chapter built differently from the rest. Returns True when it was changed."""
    missing = missing_chapters(job)
    if not missing:
        return False
    page = await new_page(context, block_assets=True)
    try:
        throttle = Throttle(LIST_PAGE_INTERVAL)
        task.message = "Comprobando que el texto de los capítulos se lee bien…"
        probe = job["chapters"][missing[0]]["url"]
        html = await with_backoff(task, throttle, lambda: load(page, task, probe))
        if validate_content_text(_text_in(html, job["content_selector"]), [])[0]:
            return False
        selector, _sample, _consistent = await choose_text_selector(page, task, throttle, job["chapters"], [])
        if selector and selector != job["content_selector"]:
            job["content_selector"] = selector
            await asyncio.to_thread(jobstore.save_meta, job)
            return True
        return False
    finally:
        await page.close()


async def download(context, task: Task, job: dict, indexes: list[int]) -> dict:
    """Download *indexes* and write the EPUB with everything saved so far, even if the run stopped early."""
    if not job["results"] or "otra plantilla" in job.get("stopped", ""):
        await repair_selector(context, task, job)
    stopped = await run_pool(context, task, job, indexes)
    if not job["results"]:
        raise UserError(STOP_TEXT.get(stopped, "No se pudo leer ningún capítulo, así que no se creó el EPUB."))
    task.message = "Creando el EPUB…"
    ordered = [
        (job["chapters"][i]["title"] or f"Capítulo {i + 1}", job["results"][i]["html"]) for i in sorted(job["results"])
    ]
    book, source = job["book"], job.get("source", {})
    await asyncio.to_thread(
        create_epub, book["title"], book["author"], book["language"], ordered, job["output"],
        jobstore.load_cover(job), source.get("site_name", ""), source.get("url", ""),
    )
    job["finished"] = not missing_chapters(job)
    await asyncio.to_thread(jobstore.save_meta, job)
    return job_summary(job, stopped)


def missing_chapters(job: dict) -> list[int]:
    return [i for i in range(len(job["chapters"])) if i not in job["results"]]


def job_summary(job: dict, stopped: str = "") -> dict:
    return {
        "saved": len(job["results"]),
        "total": len(job["chapters"]),
        "missing": len(missing_chapters(job)),
        "stopped": STOP_TEXT.get(stopped, ""),
        "output": job.get("output", ""),
        "failures": [
            {
                "index": index,
                "title": job["chapters"][index]["title"] or f"Capítulo {index + 1}",
                "reason": explain_failure(failure["reason"]),
            }
            for index, failure in sorted(job["failures"].items())
        ],
    }
