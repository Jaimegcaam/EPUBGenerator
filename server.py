import base64
import binascii
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

import downloads
import jobstore
import mailer
import paths
import updater
import workflows
from browser import BrowserSession
from detect import check_chapters
from version import APP_VERSION
from web_to_epub import normalize_cover

HOST = "127.0.0.1"
FIRST_PORT = 8642  # 5000 is taken by AirPlay on recent macOS versions
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
MAX_REQUEST_BYTES = 30 * 1024 * 1024  # a cover picked from the computer travels inside a request

app = Flask(__name__, static_folder=str(paths.RESOURCE_DIR / "static"), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
_session = None
_session_lock = threading.Lock()
tasks: dict[str, workflows.Task] = {}
jobs: dict[str, dict] = {}
download_queue = None  # created below, once remember_site exists
native = None  # set by the desktop window (main.py): native file dialogs. ``None`` when running in a browser tab


def session() -> BrowserSession:
    global _session
    with _session_lock:
        if _session is None:
            _session = BrowserSession()
        return _session


def shutdown() -> None:
    """Close the work browser; called when the app window closes."""
    if _session is not None:
        _session.close()


@app.before_request
def only_this_computer():
    """Refuse anything that is not the app's own page talking to its own server."""
    if request.host.split(":")[0] not in ALLOWED_HOSTS:  # DNS rebinding
        abort(403)
    origin = request.headers.get("Origin")
    if origin and urlparse(origin).hostname not in ALLOWED_HOSTS:  # another website trying to drive the app
        abort(403)
    if request.method not in ("GET", "HEAD") and request.mimetype != "application/json":
        abort(415)  # plain forms from other pages cannot send JSON without a CORS check, which we never allow


# --- Helpers --------------------------------------------------------------------


def error(message: str, status: int = 400):
    return jsonify({"error": message}), status


def normalize_url(raw: str) -> str:
    """Return a clean http(s) URL, or ``""`` if *raw* is not one."""
    raw = (raw or "").strip()
    if raw and "://" not in raw:
        raw = "https://" + raw
    parsed = urlparse(raw)
    try:
        port = parsed.port  # raises for malformed ports such as "javascript:alert(1)"
    except ValueError:
        return ""
    hostname = parsed.hostname or ""
    if parsed.scheme not in ("http", "https") or not re.fullmatch(r"[\w.-]+", hostname) or port == 0:
        return ""
    return raw


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").removeprefix("www.")


def load_configs() -> dict:
    """Site settings: the ones shipped with the app, overridden by what this person has taught it."""
    configs = {}
    for file in (paths.RESOURCE_DIR / "sites_config.json", paths.USER_SITES_FILE):
        try:
            configs.update(json.loads(file.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return configs


def save_site_config(host: str, config: dict) -> None:
    try:
        mine = json.loads(paths.USER_SITES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        mine = {}
    mine[host] = {"name": load_configs().get(host, {}).get("name", host), **config}
    paths.USER_SITES_FILE.parent.mkdir(parents=True, exist_ok=True)
    paths.USER_SITES_FILE.write_text(json.dumps(mine, ensure_ascii=False, indent=2), encoding="utf-8")


def running_task():
    return next((t for t in tasks.values() if t.status == "running"), None)


def busy_response():
    """The answer for a request that cannot start because a task is running, or ``None`` when it is free."""
    busy = running_task()
    if busy:
        return jsonify({"error": "Ya hay una tarea en marcha. Espera a que termine o cancélala.", "task_id": busy.id}), 409
    return None


def start_task(kind: str, work, visible: bool = False):
    """Run ``work(context, task)`` in the browser; only one task at a time."""
    busy = busy_response()
    if busy:
        return busy
    task = workflows.Task(kind)
    tasks[task.id] = task
    task.future = session().submit(lambda context: work(context, task), visible=visible)
    task.future.add_done_callback(task.finish)
    return jsonify({"task_id": task.id})


def safe_filename(title: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", title).strip(" .")
    return name[:80] or "novela"


def unique_output(title: str) -> str:
    """A new file name in the books folder; never overwrites a book that is already there."""
    folder = paths.default_output_dir()
    folder.mkdir(parents=True, exist_ok=True)
    base = safe_filename(title)
    candidate, number = folder / f"{base}.epub", 2
    while candidate.exists():
        candidate = folder / f"{base} ({number}).epub"
        number += 1
    return str(candidate)


def clean_chapters(raw) -> list[dict] | None:
    """Validate chapters sent by the page: ``[{"title", "url"}]`` with http(s) URLs."""
    if not isinstance(raw, list) or not raw:
        return None
    chapters = []
    for item in raw:
        url = normalize_url(item.get("url", "")) if isinstance(item, dict) else ""
        if not url:
            return None
        chapters.append({"title": str(item.get("title", ""))[:300], "url": url})
    return chapters


def cover_from_data_uri(raw) -> bytes | None:
    """The JPEG for a cover sent as a ``data:image/…;base64,`` address. ``None`` when there is no cover.

    Raises ValueError when something was sent that is not a usable picture."""
    if not raw:
        return None
    match = re.fullmatch(r"data:image/[\w.+-]+;base64,([A-Za-z0-9+/=\s]+)", str(raw))
    if not match:
        raise ValueError("La portada no es una imagen válida.")
    try:
        jpeg = normalize_cover(base64.b64decode(match.group(1)))
    except (binascii.Error, ValueError):
        jpeg = None
    if jpeg is None:
        raise ValueError("La portada no es una imagen válida o es demasiado grande.")
    return jpeg


def get_job(job_id: str) -> dict | None:
    """A download, from memory or, after a restart, from disk."""
    if job_id not in jobs:
        job = jobstore.load(job_id)
        if job is None:
            return None
        jobs[job_id] = job
    return jobs[job_id]


def finished_epub(job_id: str):
    """``(job, path)`` for a book that exists, else ``(None, None)``."""
    job = get_job(job_id)
    path = Path(job.get("output", "")) if job else None
    return (job, path) if job and path and path.is_file() else (None, None)


# --- Pages and API ---------------------------------------------------------------


@app.route("/")
def index():
    response = send_from_directory(app.static_folder, "index.html")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/api/info")
def info():
    return jsonify({
        "version": APP_VERSION,
        "desktop": native is not None,
        "books_folder": str(paths.default_output_dir()),
    })


@app.route("/api/update")
def update_info():
    """Is there a newer version on GitHub? (Only the installed desktop app looks.)"""
    return jsonify(updater.check() if native is not None else {"available": False})


@app.route("/api/update/install", methods=["POST"])
def update_install():
    if running_task():
        return error("Espera a que termine la tarea en marcha antes de actualizar.", 409)
    update = updater.check()
    if not update.get("available"):
        return error("Ya tienes la última versión.")
    try:
        outcome = updater.install(update)
    except updater.UpdateError as exc:
        return error(str(exc))
    if outcome == "restart":  # the installer replaces our files: leave the way
        threading.Timer(1.5, lambda: (shutdown(), os._exit(0))).start()
    return jsonify({"outcome": outcome})


def load_catalog() -> list[dict]:
    try:
        data = json.loads((paths.RESOURCE_DIR / "catalog.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [site for site in data if isinstance(site, dict) and site.get("id") and site.get("url")]


@app.route("/api/catalog")
def catalog():
    """The websites the person can browse from inside the app."""
    return jsonify({"sites": load_catalog()})


def explore_address(site: dict, data: dict) -> str:
    """The page of a website to read for a request from the Explore screen: a search, a genre or a section."""
    try:
        page = min(max(int(data.get("page") or 1), 1), 200)
    except (TypeError, ValueError):
        page = 1
    query = str(data.get("query", "")).strip()[:100]
    if query and site.get("search"):
        return site["search"].replace("{q}", quote_plus(query))
    for key, field in (("genre", "genres"), ("section", "sections")):
        entries = site.get(field) or []
        index = data.get(key)
        if isinstance(index, int) and 0 <= index < len(entries):
            return entries[index]["url"].replace("{page}", str(page))
    sections = site.get("sections") or []
    return sections[0]["url"].replace("{page}", str(page)) if sections else ""


@app.route("/api/search", methods=["POST"])
def search_novels():
    data = request.get_json(silent=True) or {}
    site = next((s for s in load_catalog() if s["id"] == data.get("site")), None)
    if site is None:
        return error("Elige una de las webs de la lista.")
    url = explore_address(site, data)
    if not url:
        return error("Escribe el nombre de la novela que buscas.")
    return start_task("search", lambda context, task: workflows.search_site(context, task, url))


@app.route("/api/analyze", methods=["POST"])
def analyze():
    data = request.get_json(silent=True) or {}
    url = normalize_url(data.get("url", ""))
    if not url:
        return error("Escribe la dirección completa de la novela, por ejemplo https://ejemplo.com/mi-novela")
    saved = load_configs().get(host_of(url), {})
    return start_task(
        "analyze",
        lambda context, task: workflows.analyze(
            context, task, url, saved,
            list_selector=str(data.get("chapter_list_selector", "")),
            content_selector=str(data.get("content_selector", "")),
        ),
    )


@app.route("/api/check", methods=["POST"])
def check():
    """Numbering and title warnings for the chapters in their current order."""
    chapters = clean_chapters((request.get_json(silent=True) or {}).get("chapters"))
    if not chapters:
        return error("No hay capítulos que revisar.")
    summary = check_chapters(chapters)
    return jsonify({"summary": summary, "chapters": [{"number": c["number"], "warnings": c["warnings"]} for c in chapters]})


@app.route("/api/preview", methods=["POST"])
def preview():
    data = request.get_json(silent=True) or {}
    selector = str(data.get("content_selector", "")).strip()
    items = clean_chapters(data.get("chapters"))
    if not selector or not items:
        return error("Falta el texto de los capítulos para probar.")
    indexes = data.get("indexes") or []
    if len(items) != len(indexes):
        return error("Datos incompletos.")
    for item, index in zip(items, indexes):
        item["index"] = int(index)
    return start_task("preview", lambda context, task: workflows.preview(context, task, selector, items))


@app.route("/api/pick", methods=["POST"])
def pick():
    data = request.get_json(silent=True) or {}
    kind = data.get("kind")
    url = normalize_url(data.get("url", ""))
    if kind not in ("list", "content") or not url:
        return error("Petición no válida.")
    return start_task("pick", lambda context, task: workflows.pick(context, task, kind, url), visible=True)


@app.route("/api/download", methods=["POST"])
def download():
    data = request.get_json(silent=True) or {}
    chapters = clean_chapters(data.get("chapters"))
    selector = str(data.get("content_selector", "")).strip()
    if not chapters or not selector:
        return error("Faltan capítulos o el texto de los capítulos.")
    try:
        cover = cover_from_data_uri(data.get("cover"))
    except ValueError as exc:
        return error(str(exc))
    book = data.get("book") or {}
    source = data.get("source") or {}
    title = str(book.get("title", "")).strip() or "Novela"
    job = {
        "id": jobstore.new_id(),
        "created": time.time(),
        "chapters": chapters,
        "content_selector": selector,
        "book": {
            "title": title[:200],
            "author": str(book.get("author", "")).strip()[:120],
            "language": str(book.get("language", "")).strip()[:10],
        },
        "source": {
            "site_name": str(source.get("site_name", "")).strip()[:80],
            "url": normalize_url(source.get("url", "")),
        },
        "output": unique_output(title),
        "results": {},
        "failures": {},
        "finished": False,
        "site": {
            "host": host_of(chapters[0]["url"]),
            "chapter_list_selector": str(data.get("chapter_list_selector", "")),
            "pagination_pattern": str(data.get("pagination_pattern", "")),
        },
    }
    jobstore.save_cover(job, cover)
    jobstore.save_meta(job)
    queue().add(job)
    return jsonify({"job_id": job["id"]})


# --- Downloads left half-way and finished books -------------------------------------


def queue() -> "downloads.DownloadQueue":
    global download_queue
    if download_queue is None:
        download_queue = downloads.DownloadQueue(session, jobs, on_finished=remember_site)
    return download_queue


@app.route("/api/queue")
def get_queue():
    q = queue()
    return jsonify({"jobs": q.snapshot(), "active": q.active_count()})


@app.route("/api/jobs")
def list_jobs():
    """Half-done downloads that are not in the queue right now."""
    active = {i for i, j in jobs.items() if j.get("state") in downloads.ACTIVE}
    return jsonify({"jobs": [j for j in jobstore.unfinished() if j["id"] not in active]})


@app.route("/api/jobs/<job_id>/cancel", methods=["POST"])
def cancel_download(job_id):
    return jsonify({"ok": queue().cancel(job_id)})


@app.route("/api/jobs/<job_id>/retry", methods=["POST"])
@app.route("/api/jobs/<job_id>/resume", methods=["POST"])
def resume(job_id):
    job = get_job(job_id)
    if job is None or (job.get("finished") and not workflows.missing_chapters(job)) or not workflows.missing_chapters(job):
        return error("No hay capítulos pendientes.", 404)
    queue().add(job)
    return jsonify({"job_id": job_id})


@app.route("/api/jobs/<job_id>", methods=["DELETE"])
def discard(job_id):
    job = jobs.get(job_id)
    if job is not None and job.get("state") in downloads.ACTIVE:
        return error("Cancela la descarga antes de descartarla.", 409)
    queue().remove(job_id)
    jobs.pop(job_id, None)
    jobstore.delete(job_id)
    return jsonify({"ok": True})


@app.route("/api/jobs/<job_id>/epub")
def epub(job_id):
    job, path = finished_epub(job_id)
    if job is None:
        return error("El archivo ya no está disponible.", 404)
    return send_file(path, as_attachment=True, download_name=path.name)


@app.route("/api/jobs/<job_id>/save-as", methods=["POST"])
def save_as(job_id):
    """Copy the finished book wherever the person chooses (native 'save as' window)."""
    job, path = finished_epub(job_id)
    if job is None:
        return error("El archivo ya no está disponible.", 404)
    if native is None:
        return error("Esta función solo está en la aplicación de escritorio.", 400)
    chosen = native.save_dialog(path.name)
    if not chosen:
        return jsonify({"cancelled": True})
    try:
        Path(chosen).write_bytes(path.read_bytes())
    except OSError as exc:
        return error(f"No se pudo guardar el archivo: {exc.strerror or exc}")
    return jsonify({"saved": chosen})


@app.route("/api/jobs/<job_id>/reveal", methods=["POST"])
def reveal(job_id):
    """Show the book in the system's file manager."""
    job, path = finished_epub(job_id)
    if job is None:
        return error("El archivo ya no está disponible.", 404)
    if sys.platform == "win32":
        subprocess.Popen(["explorer", f"/select,{path}"])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent)])
    return jsonify({"ok": True})


@app.route("/api/jobs/<job_id>/email", methods=["POST"])
def email_book(job_id):
    job, path = finished_epub(job_id)
    if job is None:
        return error("El archivo ya no está disponible.", 404)
    to = str((request.get_json(silent=True) or {}).get("to", ""))
    try:
        mailer.send_epub(to, str(path), job["book"]["title"], job["book"].get("author", ""))
    except mailer.MailError as exc:
        return error(str(exc))
    return jsonify({"sent_to": to.strip()})


# --- Mail settings -----------------------------------------------------------------


@app.route("/api/settings")
def get_settings():
    presets = [{"key": key, **preset} for key, preset in mailer.PRESETS.items()]
    return jsonify({"mail": mailer.public_settings(), "presets": presets})


@app.route("/api/settings", methods=["POST"])
def post_settings():
    try:
        return jsonify({"mail": mailer.save_settings(request.get_json(silent=True) or {})})
    except mailer.MailError as exc:
        return error(str(exc))


@app.route("/api/settings/test", methods=["POST"])
def test_mail():
    try:
        return jsonify({"sent_to": mailer.send_test()})
    except mailer.MailError as exc:
        return error(str(exc))


@app.route("/api/open-url", methods=["POST"])
def open_url():
    """Open a help page in the person's normal browser (links inside the app window cannot)."""
    url = str((request.get_json(silent=True) or {}).get("url", ""))
    if not url.startswith("https://") or not normalize_url(url):
        return error("Dirección no válida.")
    webbrowser.open(url)
    return jsonify({"ok": True})


def remember_site(job: dict) -> None:
    """Keep the selectors that just produced a book so the next visit starts from them."""
    site = job.get("site") or {}
    if site.get("host") and site.get("chapter_list_selector"):
        save_site_config(site["host"], {
            "chapter_list_selector": site["chapter_list_selector"],
            "content_selector": job["content_selector"],
            "pagination_pattern": site.get("pagination_pattern", ""),
        })


# --- Tasks --------------------------------------------------------------------------


def public_task(task: workflows.Task) -> dict:
    data = task.public()
    if task.status == "running" and _session is not None and _session.status:
        data["message"] = _session.status  # e.g. the browser is being prepared for the first time
    return data


@app.route("/api/tasks/current")
def current_task():
    """The task that is running now, so a reloaded page can pick it up again."""
    task = running_task()
    return jsonify({"task": public_task(task) if task else None})


@app.route("/api/tasks/<task_id>")
def task_status(task_id):
    task = tasks.get(task_id)
    if task is None:
        return error("Tarea no encontrada.", 404)
    return jsonify(public_task(task))


@app.route("/api/tasks/<task_id>/cancel", methods=["POST"])
def cancel_task(task_id):
    task = tasks.get(task_id)
    if task is None:
        return error("Tarea no encontrada.", 404)
    if task.future is not None:
        task.future.cancel()
    return jsonify({"ok": True})


# --- Running it -------------------------------------------------------------------------


def disable_windows_quick_edit() -> None:
    """Clicking inside the Windows console would otherwise freeze the server."""
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_uint()
        if handle and kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            enable_extended_flags, enable_quick_edit_mode = 0x0080, 0x0040
            kernel32.SetConsoleMode(handle, (mode.value | enable_extended_flags) & ~enable_quick_edit_mode)
    except (AttributeError, OSError):
        pass


def free_port() -> int:
    for port in range(FIRST_PORT, FIRST_PORT + 20):
        with socket.socket() as probe:
            if probe.connect_ex((HOST, port)) != 0:
                return port
    raise RuntimeError("No hay ningún puerto libre para iniciar la aplicación.")


if __name__ == "__main__":
    # Developer mode: serve the app and open it in a normal browser tab. The desktop app starts from main.py.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    disable_windows_quick_edit()
    jobstore.prune_finished()
    port = free_port()
    print(f"EPUBGenerator está funcionando en http://{HOST}:{port}/")
    print("Deja esta ventana abierta mientras uses la aplicación. Ciérrala para terminar.")
    threading.Timer(1.0, lambda: webbrowser.open(f"http://{HOST}:{port}/")).start()
    app.run(host=HOST, port=port, debug=False, threaded=True)
