"""One visible browser window, owned by a dedicated thread, shared by every task."""

import asyncio
import os
import subprocess
import sys
import threading
from pathlib import Path

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

import paths
from web_to_epub import NeedsHuman

# Prefer the browser people already have: it passes security checks more often.
CHANNELS = ("chrome", "msedge", None)
HOME_PAGE = (
    "<title>EPUBGenerator</title>"
    "<body style='font:16px system-ui;margin:4rem;color:#333'>"
    "<h2>Ventana de trabajo de EPUBGenerator</h2>"
    "<p>Déjala abierta mientras descargas. Si una página pide una verificación, resuélvela aquí.</p></body>"
)
INSTALLING_TEXT = "Preparando el navegador de la aplicación (solo la primera vez, puede tardar unos minutos)…"


def use_own_browser_folder() -> None:
    """Keep the downloaded browser in the user's data folder, whether or not the app is installed."""
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(paths.BROWSERS_DIR)


class BrowserSession:
    def __init__(self, profile_dir: Path | None = None):
        self._profile_dir = str(profile_dir or paths.PROFILE_DIR)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="browser", daemon=True)
        self._thread.start()
        self._playwright = None
        self._context = None
        self._lock = None
        self._visible = False
        self.status = ""  # what the browser is doing while there is no task text to show (first-run install)

    def submit(self, work, visible: bool = False, on_visible=None):
        """Run ``await work(context)`` on the browser thread; returns a concurrent future.

        The browser works in the background (no window). It is shown only when *visible* is set, or when a
        website demands a human check: then *work* runs again with a window, which closes when it ends.
        """
        return asyncio.run_coroutine_threadsafe(self._run(work, visible, on_visible), self._loop)

    async def _run(self, work, visible, on_visible):
        if not visible:
            try:
                return await work(await self._get_context(False))
            except NeedsHuman:
                if on_visible:
                    on_visible()
        try:
            return await work(await self._get_context(True))
        finally:
            await self._hide()

    async def _hide(self):
        """Back to working in the background."""
        async with self._lock:
            if self._context is not None and self._visible:
                context, self._context = self._context, None
                try:
                    await context.close()
                except Exception:
                    pass

    async def _get_context(self, visible: bool):
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self._context is not None and self._visible != visible:
                context, self._context = self._context, None
                try:
                    await context.close()
                except Exception:
                    pass
            if self._context is not None:
                return self._context
            if self._playwright is None:
                use_own_browser_folder()
                self._playwright = await async_playwright().start()
            Path(self._profile_dir).mkdir(parents=True, exist_ok=True)
            context = await self._launch(visible)
            context.on("close", lambda *_: self._forget(context))
            context.epubgen_headless = not visible
            if visible:
                home = context.pages[0] if context.pages else await context.new_page()
                await home.set_content(HOME_PAGE)
            self._visible = visible
            self._context = context
            return context

    def _forget(self, context) -> None:
        if self._context is context:
            self._context = None

    async def _launch(self, visible: bool):
        options = dict(
            user_data_dir=self._profile_dir,
            headless=not visible,
            viewport=None,
            args=["--disable-blink-features=AutomationControlled"],
            ignore_default_args=["--enable-automation"],
        )
        for channel in CHANNELS:
            try:
                return await self._playwright.chromium.launch_persistent_context(channel=channel, **options)
            except PlaywrightError as exc:
                if channel is not None:
                    continue
                if "Executable doesn't exist" not in str(exc):
                    raise
                self.status = INSTALLING_TEXT
                try:
                    await asyncio.to_thread(self._install_browser)
                finally:
                    self.status = ""
                return await self._playwright.chromium.launch_persistent_context(**options)

    @staticmethod
    def _install_browser() -> None:
        """First run on a computer without Chrome or Edge: fetch the browser Playwright ships with."""
        from playwright._impl._driver import compute_driver_executable, get_driver_env

        node, cli = compute_driver_executable()
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        subprocess.run([node, cli, "install", "chromium"], check=True, env=get_driver_env(), creationflags=flags)

    def close(self) -> None:
        """Close the browser window and stop; called when the app quits."""
        if self._context is None and self._playwright is None:
            return

        async def shutdown():
            try:
                if self._context is not None:
                    await self._context.close()
                if self._playwright is not None:
                    await self._playwright.stop()
            except Exception:
                pass

        try:
            asyncio.run_coroutine_threadsafe(shutdown(), self._loop).result(timeout=10)
        except Exception:
            pass
