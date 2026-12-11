"""Where EPUBGenerator keeps things.

The installed app lives in a read-only place (Program Files, /Applications), so everything it writes
goes to the user's own folders instead.
"""

import os
import sys
from pathlib import Path

APP_NAME = "EPUBGenerator"
FROZEN = bool(getattr(sys, "frozen", False))

# Files shipped with the app (the web interface, default site settings).
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))


def _data_dir() -> Path:
    override = os.environ.get("EPUBGEN_DATA_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / APP_NAME


DATA_DIR = _data_dir()
JOBS_DIR = DATA_DIR / "jobs"
PROFILE_DIR = DATA_DIR / "browser_profile"
BROWSERS_DIR = DATA_DIR / "browsers"
SETTINGS_FILE = DATA_DIR / "settings.json"
USER_SITES_FILE = DATA_DIR / "sites_config.json"
LOG_FILE = DATA_DIR / "app.log"


def default_output_dir() -> Path:
    """Where finished books go: Documents/EPUBGenerator (or EPUBGEN_OUTPUT_DIR)."""
    override = os.environ.get("EPUBGEN_OUTPUT_DIR")
    if override:
        return Path(override)
    documents = Path.home() / "Documents"
    return (documents if documents.exists() else Path.home()) / APP_NAME
