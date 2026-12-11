"""EPUBGenerator desktop app: the local server shown in its own native window."""

import os
import sys
import threading

import paths


def route_output_to_log() -> None:
    """A windowed app has no console; keep a log file people can send when something goes wrong."""
    if sys.stdout is not None and sys.stderr is not None and not paths.FROZEN:
        return
    try:
        paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
        if paths.LOG_FILE.exists() and paths.LOG_FILE.stat().st_size > 1_000_000:
            paths.LOG_FILE.write_text("", encoding="utf-8")
        log = open(paths.LOG_FILE, "a", encoding="utf-8", buffering=1)
    except OSError:
        log = open(os.devnull, "w")
    sys.stdout = sys.stderr = log


class NativeWindow:
    """What the server needs from the window: the system's 'save as' dialog."""

    def __init__(self, webview, window):
        self.webview, self.window = webview, window

    def save_dialog(self, filename: str) -> str | None:
        kind = self.webview.FileDialog.SAVE if hasattr(self.webview, "FileDialog") else self.webview.SAVE_DIALOG
        chosen = self.window.create_file_dialog(kind, save_filename=filename, file_types=("Libro EPUB (*.epub)",))
        if not chosen:
            return None
        path = chosen if isinstance(chosen, str) else chosen[0]
        return path if path.lower().endswith(".epub") else path + ".epub"


def main() -> None:
    route_output_to_log()

    import server

    try:
        import webview
    except ImportError:  # no window toolkit on this system: use the normal browser instead
        server.disable_windows_quick_edit()
        import webbrowser

        port = server.free_port()
        threading.Timer(1.0, lambda: webbrowser.open(f"http://{server.HOST}:{port}/")).start()
        server.app.run(host=server.HOST, port=port, debug=False, threaded=True)
        return

    from werkzeug.serving import make_server

    import jobstore

    jobstore.prune_finished()
    port = server.free_port()
    http = make_server(server.HOST, port, server.app, threaded=True)
    threading.Thread(target=http.serve_forever, name="http", daemon=True).start()

    window = webview.create_window(
        "EPUBGenerator", f"http://{server.HOST}:{port}/", width=1240, height=820, min_size=(900, 620)
    )
    server.native = NativeWindow(webview, window)
    try:
        webview.start()
    finally:
        server.shutdown()
        http.shutdown()
    os._exit(0)  # do not wait for background threads


if __name__ == "__main__":
    main()
