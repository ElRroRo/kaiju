"""UNCTADstat maritime: liner connectivity, port connectivity, seaborne trade, container ports.

CC BY 3.0 IGO (UNCTADstat "About" page, verified 2026-11-04: "All materials
provided on this website are copyrighted under the Creative Commons Attribution
3.0 IGO license"). The Data Centre is a JavaScript app, but its bulk files come
from a plain endpoint found by asking it for a wrong file name (the error names
the right shape):

    https://unctadstat-api.unctad.org/bulkdownload/US.<Report>/US_<Report>

which answers with a **7z archive** of one CSV (`US_<Report>.csv.7z`). Python's
standard library cannot read 7z, so extraction needs the `7z`, `7zz` or `7za`
command (p7zip) or the `py7zr` package. Neither is installed in the project
venv; `/usr/bin/7z` exists on a Linux machine. Without one the adapter
raises a NetError that says so, never zero rows. The archive is extracted into
its own fresh temp folder and only the CSV inside is read.

Four reports, measured live 2026-11-04:

| report | rows | grain | taken |
| US.LSCI | 15,014 | economy x quarter, 2006Q1-2026Q3 | all 191 economies |
| US.PLSCI | 76,004 | port x quarter, 2006Q1-2026Q3, 1,354 ports | the 255 ports whose mean of the last four quarters is 100 or more |
| US.SeaborneTrade | 12,797 | economy x cargo x year, 2000-2024 | 70 groups (World, regions, income groups) x 9 cargo types, plus the freight total for each of 238 countries |
| US.ContPortThroughput | 396 | economy x year, TEU, 2010-2024 | 66 groups and 136 countries |

Why not everything: the PLSCI would be 1,354 quarterly series (most of them
small ports) and the seaborne file 2,729 annual ones; the cuts keep the
signal (the big ports, the aggregates) at ~1,100 series. Both thresholds are
constants at the top of this module. A port that falls below the threshold stops
being refreshed and the staleness check then reports it.

Dates: a quarter `2026Q03` is the first day of that quarter (the UNCTAD code
pads the quarter to two digits), a year is 1 January. Index values are relative
to the Q1 2023 average = 100. Blank cells (flagged "Missing value") are skipped.
All series are revising: UNCTAD revises past quarters and years.

Pure ASCII by project convention.
"""

import csv
import datetime as _dt
import io
import os
import re
import shutil
import subprocess
import tempfile

from . import Series, adapter
from .. import net

BULK = "https://unctadstat-api.unctad.org/bulkdownload/US.%s/US_%s"
PORT_MIN_INDEX = 100.0       # mean of the last four quarters
SEABORNE_COUNTRY_CARGO = "30"       # freight loaded and discharged
LAST_QUARTERS = 4


def extract_7z(data, member):
    """Return the bytes of `member` from a 7z archive. Needs 7z/7zz/7za or py7zr."""
    tmp = tempfile.mkdtemp(prefix="kaiju-7z-")
    try:
        if not member or ".." in member or "/" in member or "\\" in member or os.path.isabs(member):
            raise net.NetError("refusing archive member %r: only a plain file name" % member)
        arc = os.path.join(tmp, "in.7z")
        with open(arc, "wb") as f:
            f.write(data)
        out = os.path.join(tmp, "out")
        os.makedirs(out)
        try:
            import py7zr
            with py7zr.SevenZipFile(arc) as z:
                z.extract(path=out, targets=[member])            # only the file asked for
        except ImportError:
            exe = next((e for e in ("7z", "7zz", "7za") if shutil.which(e)), None)
            if not exe:
                raise net.NetError("UNCTAD bulk files are 7z archives: install p7zip (a `7z`, `7zz` or `7za` "
                                   "command) or the py7zr package")
            p = subprocess.run([exe, "e", "-y", "-o" + out, arc, member], capture_output=True, timeout=300)
            if p.returncode != 0:
                raise net.NetError("%s could not read the UNCTAD archive: %s" % (exe, p.stdout[-300:].decode("utf-8", "replace")))
        path = os.path.join(out, member)
        if not os.path.exists(path):
            raise net.NetError("UNCTAD archive does not hold %s (has %r)" % (member, os.listdir(out)))
        with open(path, "rb") as f:
            return f.read()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _rows(text, need):
    rd = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    missing = [c for c in need if c not in (rd.fieldnames or [])]
    if missing:
        raise net.NetError("UNCTAD file lost columns %r (has %r)" % (missing, (rd.fieldnames or [])[:8]))
    return list(rd)


def quarter_date(q):
    m = re.fullmatch(r"(\d{4})Q0?([1-4])", q.strip())
    if not m:
        raise net.NetError("UNCTAD quarter code %r is not YYYYQnn" % q)
    return _dt.date(int(m.group(1)), 3 * int(m.group(2)) - 2, 1)


def _num(s):
    s = (s or "").strip()
    return float(s) if s else None


def _safe(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", s.strip()).strip("_").upper()


IDX = "Index (average Q1 2023 = 100)"


def parse_lsci(text):
    rows = _rows(text, ["Quarter", "Economy", "Economy Label", IDX])
    by, lab = {}, {}
    for r in rows:
        v = _num(r[IDX])
        if v is not None:
            by.setdefault(r["Economy"], {})[quarter_date(r["Quarter"])] = v
            lab[r["Economy"]] = r["Economy Label"]
    return [Series("LSCI_" + e, o, title="UNCTAD liner shipping connectivity index, %s" % lab[e], unit="index",
                   freq="Q", revising=True, revision_window_days=800) for e, o in sorted(by.items())]


def parse_plsci(text, min_index=PORT_MIN_INDEX):
    rows = _rows(text, ["Quarter", "Port", "Port Label", IDX])
    by, lab = {}, {}
    for r in rows:
        v = _num(r[IDX])
        if v is not None:
            by.setdefault(r["Port"], {})[quarter_date(r["Quarter"])] = v
            lab[r["Port"]] = r["Port Label"]
    out = []
    for p, o in sorted(by.items()):
        last = sorted(o)[-LAST_QUARTERS:]
        if sum(o[d] for d in last) / len(last) >= min_index:
            out.append(Series("PLSCI_" + _safe(p), o, title="UNCTAD port liner shipping connectivity index, %s" % lab[p],
                              unit="index", freq="Q", revising=True, revision_window_days=800))
    return out


def parse_seaborne(text):
    col = "Metric tons in thousands"
    rows = _rows(text, ["Year", "Economy", "Economy Label", "CargoType", "CargoType Label", col])
    by, lab = {}, {}
    for r in rows:
        v = _num(r[col])
        if v is None:
            continue
        group = len(r["Economy"]) == 4
        if not group and r["CargoType"] != SEABORNE_COUNTRY_CARGO:
            continue
        key = (r["Economy"], r["CargoType"])
        by.setdefault(key, {})[_dt.date(int(r["Year"]), 1, 1)] = v
        lab[key] = (r["Economy Label"], r["CargoType Label"])
    return [Series("SEABORNE_%s_%s" % (e, c), o, title="UNCTAD seaborne trade, %s: %s (thousand tonnes)" % lab[(e, c)],
                   unit="thousand_tonnes", freq="A", revising=True, revision_window_days=1100)
            for (e, c), o in sorted(by.items())]


def parse_container(text):
    col = "TEU (Twenty foot Equivalent Unit)"
    rows = _rows(text, ["Year", "Economy", "Economy Label", col])
    by, lab = {}, {}
    for r in rows:
        v = _num(r[col])
        if v is not None:
            by.setdefault(r["Economy"], {})[_dt.date(int(r["Year"]), 1, 1)] = v
            lab[r["Economy"]] = r["Economy Label"]
    return [Series("CONTPORT_" + e, o, title="UNCTAD container port throughput, %s (TEU)" % lab[e], unit="teu",
                   freq="A", revising=True, revision_window_days=1100) for e, o in sorted(by.items())]


REPORTS = (("LSCI", parse_lsci, 150), ("PLSCI", parse_plsci, 150), ("SeaborneTrade", parse_seaborne, 500),
           ("ContPortThroughput", parse_container, 150))


@adapter("unctad")
def fetch(ctx):
    for rep, parse, floor in REPORTS:
        data, _ = net.get(BULK % (rep, rep), timeout=300)
        if not data or data[:2] != b"7z":
            raise net.NetError("UNCTAD %s bulk file is not a 7z archive (starts %r)" % (rep, (data or b"")[:30]))
        text = extract_7z(data, "US_%s.csv" % rep).decode("utf-8-sig")
        series = parse(text)
        if len(series) < floor // 3:
            raise net.NetError("UNCTAD %s gave %d series; expected at least %d" % (rep, len(series), floor // 3))
        for s in series:
            yield s
