"""Kaiju. The store folder is settled here, before any module reads KAIJU_DATA: the environment wins, then the
settings file's `data_dir` (written by the setup screen), then ~/kaiju-data."""
import os as _os

if not _os.environ.get("KAIJU_DATA"):
    from . import settings as _settings
    _os.environ["KAIJU_DATA"] = _settings.data_dir()

# Certificates are checked by the operating system, not by a bundle Python reads. Windows adds trusted roots to its
# store only when first needed, so a fresh Windows failed NOAA's GoDaddy chain ("self-signed certificate in
# certificate chain", a Windows VM test 2026-12-09); on Linux and macOS this is the same check as before.
try:
    import truststore as _truststore
    _truststore.inject_into_ssl()
except ImportError:
    pass
