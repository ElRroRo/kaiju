"""One settings file, `kaiju.local.json`, read in one place.

    {
      "keys":     {"eia": "...", "quickstats": "...", "tcmb": "...", "fred": "..."},
      "contact":  "you@example.org",          optional, for the User-Agent
      "notes_dir": "~/Notes/Kaiju",           optional, where canvases publish
      "sources":  {"fred": false, "wui": false, "imf": true, ...}
    }

The file is gitignored and never leaves the machine. `KAIJU_SETTINGS` points
somewhere else.

**Sources.** A file with a `sources` block is a new install, written by the
setup screen, and a source it does not mention takes its default: on, except
the ones whose terms limit what a tool may do with their data (`DEFAULT_OFF`),
which a user turns on knowingly. A file WITHOUT a `sources` block is an install
from before v0.8, where every source ran; it keeps running every source, so
upgrading never silently stops a download someone relied on.

**House defaults.** Paths that belong to one owner's machine (a vault, an
existing statement warehouse) are not in this file's code. An optional
`extensions/house.py` may define `DEFAULTS = {"notes_dir": ..., ...}`; it ships
only in the private repo.

Pure ASCII by project convention.
"""

import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _default_path():
    """`kaiju.local.json` beside the code in a checkout; in the user's config folder for a wheel install, whose
    code folder an upgrade replaces."""
    if os.path.isfile(os.path.join(ROOT, "pyproject.toml")):
        return os.path.join(ROOT, "kaiju.local.json")
    from . import paths
    return os.path.join(paths.config_dir(), "kaiju.local.json")


PATH = os.environ.get("KAIJU_SETTINGS") or _default_path()

# Sources whose terms limit what a tool may do with their data: tier C of the
# verified inventory, held in kaiju/source_terms.py (FRED, WUI, Yahoo, Cboe,
# IMF reports, IEA, Polymarket, Kalshi). Off until the user turns them on.
from .source_terms import DEFAULT_OFF  # noqa: E402

_cache = {"mtime": None, "data": {}, "status": "missing"}


# kaiju.readers. A stored "colab" (the archived Google Colab mode) still loads without error and acts as "local";
# only saving it is refused.
READER_MODES = ("local", "off")
READER_DEVICES = ("auto", "cuda", "mps", "cpu")


def load():
    """The settings as a dict; `{}` when there is no file or it is unreadable (see `status()`)."""
    try:
        mtime = os.path.getmtime(PATH)
    except OSError:
        _cache.update(mtime=None, data={}, status="missing")
        return {}
    if _cache["mtime"] != mtime:
        try:
            with open(PATH, encoding="utf-8") as f:
                data = json.load(f)
            ok = isinstance(data, dict)
        except (OSError, ValueError):
            data, ok = {}, False
        _cache.update(mtime=mtime, data=data if ok else {}, status="ok" if ok else "corrupt")
    return _cache["data"]


def status():
    """"ok", "missing", or "corrupt" (the file exists but is not a JSON object)."""
    load()
    return _cache["status"]


def _house(name):
    """From `extensions/house.py` (private repo only), loaded by path so it works
    whatever directory Kaiju was started from."""
    path = os.path.join(ROOT, "extensions", "house.py")
    if not os.path.isfile(path):
        return None
    if "mod" not in _house_cache:
        import importlib.util
        spec = importlib.util.spec_from_file_location("kaiju_house", path)
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
        except Exception:
            mod = None
        _house_cache["mod"] = mod
    return (getattr(_house_cache["mod"], "DEFAULTS", {}) or {}).get(name)


_house_cache = {}


def keys():
    return dict(load().get("keys") or {})


def contact():
    return os.environ.get("KAIJU_CONTACT") or load().get("contact") or None


def path_setting(name, env=None):
    """A path from the environment, the file, or the house defaults; or None."""
    v = (env and os.environ.get(env)) or load().get(name) or _house(name)
    return os.path.expanduser(v) if v else None


def flag(name):
    """A yes/no setting from the file or the house defaults; False when unset."""
    v = load().get(name)
    return bool(_house(name) if v is None else v)


def data_dir():
    """Where the store lives: KAIJU_DATA, then the file's `data_dir`, then ~/kaiju-data."""
    return os.path.expanduser(os.environ.get("KAIJU_DATA") or load().get("data_dir") or os.path.join("~", "kaiju-data"))


def save(changes):
    """Merge `changes` into the settings file and write it atomically, readable by this user only.
    `keys`, `sources` and `readers` merge key by key; an empty key value removes that key. Returns the new settings."""
    cur = dict(load())
    if _cache["status"] == "corrupt":
        # Writing now would replace the file with only these changes and lose every key in it.
        raise ValueError("%s is not readable as settings (not a JSON object); fix or move it, then save again"
                         % PATH)
    for k, v in changes.items():
        if k == "readers":
            block = dict(cur.get(k) or {})
            for name, val in (v or {}).items():
                if val in (None, ""):
                    block.pop(name, None)
                    continue
                if name == "mode" and val not in READER_MODES:
                    raise ValueError("readers.mode must be one of %s" % ", ".join(READER_MODES))
                if name == "device" and val not in READER_DEVICES:
                    raise ValueError("readers.device must be one of %s" % ", ".join(READER_DEVICES))
                block[name] = val
            cur[k] = block
        elif k in ("keys", "sources"):
            block = dict(cur.get(k) or {})
            for name, val in (v or {}).items():
                if k == "keys" and not (val or "").strip():
                    block.pop(name, None)
                else:
                    block[name] = val.strip() if k == "keys" else bool(val)
            cur[k] = block
        elif v in (None, ""):
            cur.pop(k, None)
        else:
            cur[k] = v
    os.makedirs(os.path.dirname(PATH) or ".", exist_ok=True)
    import threading
    tmp = "%s.%d-%d.tmp" % (PATH, os.getpid(), threading.get_ident())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cur, f, indent=2)
    os.replace(tmp, PATH)
    _cache["mtime"] = None
    return cur


def notes_dir():
    return path_setting("notes_dir", "KAIJU_VAULT")


def subsidiaries_db():
    """A DuckDB of declared parent-subsidiary edges (Exhibit 21 / GLEIF), read-only; None when not set."""
    return path_setting("subsidiaries_db", "KAIJU_SUBSIDIARIES_DB")


def statements_warehouse():
    """An existing copy of SEC's statement data sets in fsds's layout, read-only; None when not set."""
    return path_setting("statements_warehouse", "KAIJU_STATEMENTS_WAREHOUSE")


def source_enabled(source_id):
    doc = load()
    block = doc.get("sources")
    if not isinstance(block, dict):
        if not doc:
            return source_id not in DEFAULT_OFF     # no file, an empty one, or an unreadable one: the defaults
        return True                         # a pre-v0.8 file (settings, no switches): everything ran
    if source_id in block:
        return bool(block[source_id])
    return source_id not in DEFAULT_OFF


def sources_block_present():
    return isinstance(load().get("sources"), dict)
