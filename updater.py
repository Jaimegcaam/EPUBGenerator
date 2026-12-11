"""Finds newer versions on GitHub Releases and installs them.

Windows: downloads the installer and runs it (it replaces the installed app and reopens it).
macOS: downloads the disk image and opens it; the person drags the app over the old one.
"""

import json
import os
import platform
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from version import APP_VERSION, GITHUB_REPO

CACHE_SECONDS = 6 * 3600
DOWNLOAD_HOSTS = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
_cache = {"at": 0.0, "value": None}


class UpdateError(Exception):
    """A problem the person can act on; the message is shown as is."""


def parse_version(text: str) -> tuple[int, ...]:
    parts = []
    for piece in text.strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def is_newer(candidate: str, current: str = APP_VERSION) -> bool:
    new, old = parse_version(candidate), parse_version(current)
    return bool(new) and new > old


def pick_asset(assets: list[dict], system: str | None = None, machine: str | None = None) -> dict | None:
    """The file of a release that matches this computer."""
    system = system or sys.platform
    machine = (machine or platform.machine()).lower()
    if system == "win32":
        wanted = lambda name: name.endswith("-setup.exe")
    elif system == "darwin":
        flavour = "apple-silicon" if machine in ("arm64", "aarch64") else "intel"
        wanted = lambda name: name.endswith(".dmg") and flavour in name
    else:
        return None
    return next((a for a in assets if wanted(a.get("name", "").lower())), None)


def _fetch_latest() -> dict:
    request = urllib.request.Request(
        f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "EPUBGenerator-updater"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def check(force: bool = False) -> dict:
    """``{"available": False}`` or the newer version's details. Never raises: no connection means no news."""
    if not GITHUB_REPO:
        return {"available": False}
    if not force and _cache["value"] is not None and time.time() - _cache["at"] < CACHE_SECONDS:
        return _cache["value"]
    try:
        release = _fetch_latest()
    except Exception:
        return {"available": False}
    tag = str(release.get("tag_name", ""))
    asset = pick_asset(release.get("assets", []))
    value = {"available": False, "current": APP_VERSION}
    if is_newer(tag):
        value.update(
            available=True,
            version=tag.lstrip("vV"),
            notes=str(release.get("body") or "")[:1500],
            page=str(release.get("html_url", "")),
            asset_url=asset["browser_download_url"] if asset else "",
            asset_name=asset["name"] if asset else "",
        )
    _cache.update(at=time.time(), value=value)
    return value


def install(update: dict) -> str:
    """Download the new version and start installing it. Returns ``"restart"`` when the app must close now
    (Windows installer is running) or ``"opened"`` when the person finishes the install by hand (macOS)."""
    url = update.get("asset_url", "")
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in DOWNLOAD_HOSTS or f"/{GITHUB_REPO}/".lower() not in parsed.path.lower():
        raise UpdateError("No hay un instalador disponible para tu sistema. Descárgalo desde la página de versiones.")
    folder = Path(tempfile.mkdtemp(prefix="epubgenerator-update-"))
    target = folder / Path(parsed.path).name
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "EPUBGenerator-updater"})
        with urllib.request.urlopen(request, timeout=60) as response, open(target, "wb") as out:
            while chunk := response.read(1 << 20):
                out.write(chunk)
    except Exception as exc:
        raise UpdateError("No se pudo descargar la actualización. Revisa tu conexión e inténtalo de nuevo.") from exc
    if target.stat().st_size < 1_000_000:
        raise UpdateError("La descarga está incompleta. Inténtalo de nuevo.")

    if sys.platform == "win32":
        subprocess.Popen(
            [str(target), "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"],
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        return "restart"
    subprocess.Popen(["open", str(target)])
    return "opened"
