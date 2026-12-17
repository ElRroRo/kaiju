"""Source switches: a pre-v0.8 settings file runs everything; a new one
defaults FRED and WUI off; an explicit switch always wins.

    python tests/test_settings.py
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kaiju import settings  # noqa: E402


def _with(doc):
    d = tempfile.mkdtemp()
    p = os.path.join(d, "kaiju.local.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(doc, f)
    settings.PATH = p
    settings._cache["mtime"] = None


def main():
    orig = settings.PATH
    try:
        _with({"keys": {"fred": "x"}})
        assert settings.source_enabled("fred") and settings.source_enabled("wui")
        print("ok  a pre-v0.8 file (no sources block) keeps every source running")
        _with({"sources": {"imf": True}})
        assert not settings.source_enabled("fred") and not settings.source_enabled("wui")
        assert settings.source_enabled("imf") and settings.source_enabled("ecb")
        print("ok  a new install defaults FRED and WUI off, everything else on")
        _with({"sources": {"fred": True, "ecb": False}})
        assert settings.source_enabled("fred") and not settings.source_enabled("ecb")
        print("ok  an explicit switch wins either way")
        _with({"keys": {"eia": "k"}, "contact": "a@b.c"})
        assert settings.keys() == {"eia": "k"} and settings.contact() in ("a@b.c", os.environ.get("KAIJU_CONTACT"))
        print("ok  keys and contact read from the one file")
    finally:
        settings.PATH = orig
        settings._cache["mtime"] = None
    print("\nall settings tests passed")
    return 0


def test_settings():
    assert main() == 0


if __name__ == "__main__":
    sys.exit(main())


def _raw(text):
    d = tempfile.mkdtemp()
    p = os.path.join(d, "kaiju.local.json")
    if text is not None:
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
    settings.PATH = p
    settings._cache["mtime"] = None
    return p


def test_a_missing_or_unreadable_file_keeps_restricted_sources_off_and_is_never_overwritten():
    import pytest
    orig = settings.PATH
    try:
        for text, state in ((None, "missing"), ("{not json", "corrupt"), ("[1, 2]", "corrupt"), ('"x"', "corrupt")):
            p = _raw(text)
            assert settings.load() == {} and settings.status() == state
            assert not settings.source_enabled("fred") and settings.source_enabled("ecb")
            if state == "corrupt":
                with pytest.raises(ValueError, match="not readable"):
                    settings.save({"contact": "a@b.c"})
                assert open(p, encoding="utf-8").read() == text          # untouched
            else:
                settings.save({"contact": "a@b.c"})
                assert settings.contact() in ("a@b.c", os.environ.get("KAIJU_CONTACT"))
        _raw("{}")
        assert not settings.source_enabled("fred")                        # an empty file is not a pre-v0.8 one
    finally:
        settings.PATH = orig
        settings._cache["mtime"] = None


def test_set_profile_refuses_an_unreadable_file(tmp_path):
    import subprocess
    p = tmp_path / "kaiju.local.json"
    p.write_text("{oops", encoding="utf-8")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run([sys.executable, os.path.join(root, "tools", "set_profile.py"), "--config", str(p),
                        "--countries", "USA"], capture_output=True, text=True, timeout=120,
                       env=dict(os.environ, KAIJU_DATA=str(tmp_path / "data")))
    assert r.returncode != 0 and "nothing was changed" in (r.stdout + r.stderr)
    assert p.read_text(encoding="utf-8") == "{oops"
