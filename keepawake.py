"""Stop the computer from going to sleep while books are downloading (sleeping freezes the downloads).

Call ``hold()`` / ``release()`` from the same thread (the browser thread does). Closing the laptop lid still sleeps it.
"""

import subprocess
import sys

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

_caffeinate = None


def hold() -> None:
    global _caffeinate
    try:
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        elif sys.platform == "darwin" and (_caffeinate is None or _caffeinate.poll() is not None):
            _caffeinate = subprocess.Popen(["caffeinate", "-i"])
    except Exception:
        pass


def release() -> None:
    global _caffeinate
    try:
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        elif _caffeinate is not None:
            _caffeinate.terminate()
            _caffeinate = None
    except Exception:
        pass
