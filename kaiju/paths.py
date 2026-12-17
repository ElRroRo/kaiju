"""Where Kaiju's files outside the `kaiju` package live: the screens (`static/`), the manual (`docs/manual/`) and
the scripts the nightly jobs and the first download run (`tools/`).

In a git checkout they sit beside the package. A wheel install (`pip install kaiju-macro`) puts them in
`<prefix>/share/kaiju-macro/`, because a wheel can only carry files outside a package as data files. Everything
that reads them asks `home()`, so the two installs behave the same. Pure ASCII.
"""
import os
import sys
import sysconfig

CHECKOUT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHARE = ("share", "kaiju-macro")


def is_checkout():
    """True when Kaiju runs from a source tree (git clone, or an editable install of one)."""
    return os.path.isfile(os.path.join(CHECKOUT, "pyproject.toml"))


def home():
    """The folder holding `static/`, `docs/manual/` and `tools/`."""
    if os.path.isdir(os.path.join(CHECKOUT, "static")):
        return CHECKOUT
    for prefix in (sysconfig.get_path("data"), sys.prefix, os.path.join(os.path.expanduser("~"), ".local")):
        cand = os.path.join(prefix, *SHARE)
        if os.path.isdir(os.path.join(cand, "static")):
            return cand
    return CHECKOUT                 # nothing found: the paths below then say plainly what is missing


def static():
    return os.path.join(home(), "static")


def manual():
    return os.path.join(home(), "docs", "manual")


def tool(*parts):
    return os.path.join(home(), "tools", *parts)


def config_dir():
    """Where a wheel install keeps its settings: never inside the Python installation, which an upgrade replaces."""
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "kaiju")
