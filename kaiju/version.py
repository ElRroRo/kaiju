"""The version Kaiju runs as, and the commit it runs from. Pure ASCII."""
import functools
import os
import subprocess

VERSION = "1.0.0a1"


@functools.lru_cache(maxsize=1)
def commit():
    """The short commit of this checkout at start, or None outside a repository."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        r = subprocess.run(["git", "-C", root, "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None
