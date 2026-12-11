"""One browser, owned by a dedicated thread, shared by every task.

The browser is a normal Chrome/Edge window, because websites let a real window through their anti-robot checks far
more often than an invisible one. But the person never sees it: it is parked off-screen (or minimised on
macOS/Linux). It is brought to the front only when a human is really needed (a check that does not pass by itself, or
picking an element on a page) and it hides again afterwards.
"""

import asyncio
import os
import subprocess
import sys
import threading
from pathlib import Path

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

import paths

# Prefer the browser people already have: it passes security checks more often.
CHANNELS = ("chrome", "msedge", None)
OFFSCREEN = sys.platform == "win32"   # Windows: park the window out of sight; elsewhere: minimise it
SHOWN = {"left": 80, "top": 50, "width": 1180, "height": 820, "windowState": "normal"}
HIDDEN = {"left": -32000, "top": -32000, "windowState": "normal"} if OFFSCREEN else {"windowState": "minimized"}
HOME_PAGE = (
    "<title>EPUBGenerator</title>"
    "<body style='font:16px system-ui;margin:4rem;color:#333'>"
    "<h2>Ventana de trabajo de EPUBGenerator</h2>"
    "<p>EPUBGenerator la usa para leer las webs. Puedes ignorarla: se esconde sola.</p></body>"
)
INSTALLING_TEXT = "Preparando el navegador de la aplicación (solo la primera vez, puede tardar unos minutos)…"


def use_own_browser_folder() -> None:
    """Keep the downloaded browser in the user's data folder, whether or not the app is installed."""
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(paths.BROWSERS_DIR)


def raise_window_by_title(title: str) -> None:
    """Windows: make the browser window showing *title* the foreground window (the system normally refuses
    to let a background program take focus, so the person would never notice the window)."""
    if sys.platform != "win32" or not title:
        return
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def visit(hwnd, _):
            if user32.IsWindowVisible(hwnd):
                size = user32.GetWindowTextLengthW(hwnd)
                text = ctypes.create_unicode_buffer(size + 1)
                user32.GetWindowTextW(hwnd, text, size + 1)
                name = ctypes.create_unicode_buffer(64)
                user32.GetClassNameW(hwnd, name, 64)
                if name.value == "Chrome_WidgetWin_1" and title in text.value and text.value != "EPUBGenerator":
                    found.append(hwnd)
            return True

        user32.EnumWindows(visit, 0)
        for hwnd in found:
            user32.ShowWindow(hwnd, 9)  # restore
            user32.keybd_event(0x12, 0, 0, 0)  # a tap of Alt lets SetForegroundWindow through
            user32.SetForegroundWindow(hwnd)
            user32.keybd_event(0x12, 0, 2, 0)
    except Exception:
        pass


class BrowserSession:
    def __init__(self, profile_dir: Path | None = None):
        self._profile_dir = str(profile_dir or paths.PROFILE_DIR)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="browser", daemon=True)
        self._thread.start()
        self._playwright = None
        self._context = None
        self._lock = None
        self._shown = 0  # how many things currently need the window on screen
        self.status = ""  # what the browser is doing while there is no task text to show (first-run install)

    def submit(self, work, visible: bool = False):
        """Run ``await work(context)`` on the browser thread; returns a concurrent future.

        With *visible* the window stays on screen while the work runs (for picking an element on a page)."""
        return asyncio.run_coroutine_threadsafe(self._run(work, visible), self._loop)

    async def _run(self, work, visible):
        context = await self._get_context()
        if visible:
            await self._reveal(None)
        try:
            return await work(context)
        finally:
            if visible:
                await self._conceal()

    # --- Window: hidden unless a person is needed -----------------------------------------------

    async def _move_window(self, page, bounds: dict) -> None:
        context = self._context
        if context is None:
            return
        page = page or (context.pages[0] if context.pages else None)
        if page is None:
            return
        try:
            cdp = await context.new_cdp_session(page)
            window = await cdp.send("Browser.getWindowForTarget")
            await cdp.send("Browser.setWindowBounds", {"windowId": window["windowId"], "bounds": bounds})
            await cdp.detach()
        except Exception:
            pass  # the window simply stays where it is

    async def _reveal(self, page) -> None:
        """Put the window on screen, in front, and keep it there until every ``_conceal`` has been called."""
        self._shown += 1
        await self._move_window(page, SHOWN)
        if page is not None:
            try:
                await page.bring_to_front()
                raise_window_by_title(await page.title())
            except Exception:
                pass

    async def _conceal(self) -> None:
        self._shown = max(0, self._shown - 1)
        if self._shown == 0:
            await self._move_window(None, HIDDEN)

    # --- Starting the browser ---------------------------------------------------------------------

    async def _get_context(self):
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self._context is not None:
                return self._context
            if self._playwright is None:
                use_own_browser_folder()
                self._playwright = await async_playwright().start()
            Path(self._profile_dir).mkdir(parents=True, exist_ok=True)
            context = await self._launch()
            context.on("close", lambda *_: self._forget(context))
            context.epubgen_reveal = self._reveal      # open_page calls these when a check needs a person
            context.epubgen_conceal = self._conceal
            home = context.pages[0] if context.pages else await context.new_page()
            await home.set_content(HOME_PAGE)
            self._context = context
            self._shown = 0
            await self._move_window(home, HIDDEN)
            return context

    def _forget(self, context) -> None:
        if self._context is context:
            self._context = None

    async def _launch(self):
        args = ["--disable-blink-features=AutomationControlled"]
        if OFFSCREEN:
            args += ["--window-position=-32000,-32000", f"--window-size={SHOWN['width']},{SHOWN['height']}"]
        else:
            args += ["--start-minimized"]
        options = dict(
            user_data_dir=self._profile_dir,
            headless=False,
            viewport=None,
            args=args,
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
        """Close the browser and stop; called when the app quits."""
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
