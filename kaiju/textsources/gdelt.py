"""GDELT news records for the concept map: headlines, themes, places, tone (#52).

GDELT 2.1's Global Knowledge Graph (GKG): one record per news article seen, in
15-minute files kept permanently at data.gdeltproject.org (free, unrestricted
use with citation; verified 2026-11-03). There is NO article text: a record
carries the page title (in V2.1EXTRASXML), the URL, GDELT's themes,
organisations, locations and tone. So a GDELT mention is a headline-level,
low-confidence mention, never a fact on its own; it is context around primary
sources (the news-anchor decision in the inventory).

**Not mirrored.** The files are permanent, so a day is fetched when it is
needed (a backfill or an episode), per the owner's rule "if you can get the
same result without downloading, just do that". `step_minutes` samples the
day (every 15 minutes is all of it; 60 is a quarter).

**Time.** A record is published at its file's timestamp (when GDELT saw the
article), which is after the article went up, so a rewind can be late, never
early.

**Filter.** Only records with economic, policy or market themes and a title
are kept; trial 1 showed the theme filter must be strict (72 of 160
economy-tagged headlines had no economic content), so `KEEP` lists specific
theme prefixes.

Pure ASCII by project convention.
"""

import csv
import datetime as _dt
import io
import re
import zipfile

from .. import textstore

SOURCE = "gdelt"
csv.field_size_limit(10 ** 9)

THEME_EVENT = [
    # Taxation is NOT a tariff: ECON_TAXATION sent bridge closures and store
    # holiday hours into tariff_change on the April 2025 backfill.
    (r"(^|;)(TAX_TARIFF|ECON_TARIFF|TARIFF|TRADE_DISPUTE|ECON_FREETRADE)", "tariff_change"),
    (r"(^|;)(ECON_CENTRALBANK|ECON_INTEREST_RATES|CENTRAL_BANK)", "policy_rate_decision"),
    (r"(^|;)(ECON_STOCKMARKET|ECON_BANKRUPTCY|ECON_DEBT)", "market_move"),
    (r"(^|;)(ECON_INFLATION|ECON_PRICE)", "inflation_assessment"),
    (r"(^|;)(UNEMPLOYMENT|ECON_UNEMPLOYMENT|LAYOFF|ECON_LAYOFF)", "layoff"),
    (r"(^|;)(SANCTIONS|ECON_SANCTIONS)", "sanctions"),
    (r"(^|;)(ENV_OIL|ECON_OILPRICE|ENERGY|ENV_NATURALGAS)", "energy_supply_shock"),
    (r"(^|;)(GOV_SHUTDOWN|SHUTDOWN)", "government_shutdown"),
    (r"(^|;)(ARMEDCONFLICT|MILITARY|TERROR|KILL)", "geopolitical_conflict"),
    (r"(^|;)(ECON_TAXATION)", "fiscal_policy"),
]
KEEP = re.compile("|".join(p for p, _ in THEME_EVENT))

# Machine-written holdings churn ("X Raises Stake in Vanguard S&P 500 ETF"):
# thousands a day, no information. Found on the April 2025 backfill, where it
# ranked beside the real tariff coverage.
SPAM = re.compile(r"\b(stake|position|holdings?|shares)\b.*\b(in|of)\b.*\b(ETF|Trust|Inc\.?|Corp\.?|Fund)\b"
                  r"|\b(acquires|buys|sells|trims|boosts|raises|lowers|cuts|grows|reduces)\b.{0,40}\b(stake|position|holdings)\b"
                  r"|\bshares (sold|bought|purchased) by\b", re.I)


def is_spam(title):
    return bool(SPAM.search(title or ""))


def title_key(title):
    """Syndicated copies share a headline: normalised for grouping."""
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()[:160]


def file_urls(day, step_minutes=60):
    t = _dt.datetime(day.year, day.month, day.day)
    out = []
    while t.date() == day:
        out.append("http://data.gdeltproject.org/gdeltv2/%s.gkg.csv.zip" % t.strftime("%Y%m%d%H%M%S"))
        t += _dt.timedelta(minutes=step_minutes)
    return out


def parse_gkg(data):
    """One GKG 2.1 file (bytes of the zip) -> list of kept records (dicts)."""
    z = zipfile.ZipFile(io.BytesIO(data))
    text = z.read(z.namelist()[0]).decode("utf-8", "replace")
    out = []
    for row in csv.reader(io.StringIO(text), delimiter="\t"):
        if len(row) < 27:
            continue
        themes = row[8] or row[7] or ""
        if not KEEP.search(themes):
            continue
        tm = re.search(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", row[26] or "")
        if not tm or not tm.group(1).strip() or is_spam(tm.group(1)):
            continue
        locs = []
        for l in (row[10] or row[9] or "").split(";"):
            parts = l.split("#")
            if len(parts) > 3 and parts[2]:
                locs.append(parts[2])           # FIPS country code
        etype = event_type_for([themes])
        out.append({"gkg_id": row[0], "date": row[1], "outlet": row[3], "url": row[4],
                    "title": re.sub(r"\s+", " ", tm.group(1)).strip()[:300],
                    "themes": sorted({t.split(",")[0] for t in themes.split(";") if t})[:30],
                    "orgs": sorted({o.split(",")[0] for o in (row[14] or row[13] or "").split(";") if o})[:15],
                    "countries_fips": sorted(set(locs))[:10], "tone": (row[15] or "").split(",")[0],
                    "event_type": etype})
    return out


# GDELT uses FIPS 10-4 country codes; Kaiju uses ISO alpha-2. Only the codes
# that differ are listed (US is US in both).
FIPS_TO_ISO = {"UK": "GB", "GM": "DE", "JA": "JP", "CH": "CN", "RS": "RU", "IS": "IL", "SP": "ES", "FR": "FR",
               "IT": "IT", "CA": "CA", "MX": "MX", "IN": "IN", "BR": "BR", "AS": "AU", "KS": "KR", "TU": "TR",
               "SF": "ZA", "SZ": "CH", "SW": "SE", "NO": "NO", "EI": "IE", "NL": "NL", "BE": "BE", "PL": "PL",
               "IR": "IR", "IZ": "IQ", "SA": "SA", "AE": "AE", "EG": "EG", "TW": "TW", "VM": "VN", "ID": "ID",
               "RP": "PH", "TH": "TH", "MY": "MY", "SN": "SG", "UP": "UA", "US": "US", "EZ": "CZ", "AU": "AT"}


def collapse_copies(records, min_copies=2):
    """One record per (day, headline): the earliest copy, carrying how many
    outlets ran it. Used for history, where hourly sampling of a 210-day window
    keeps ~13,000 records a day (April 2025 measure) and the nightly event
    build would grind through millions. A headline run by only one outlet is
    dropped (`min_copies`): syndication is the salience signal GDELT gives."""
    groups = {}
    for r in records:
        key = (r["date"][:8], title_key(r["title"]))
        g = groups.get(key)
        if g is None:
            groups[key] = {"rec": r, "outlets": {r["outlet"]}, "n": 1}
        else:
            g["n"] += 1
            g["outlets"].add(r["outlet"])
            if r["date"] < g["rec"]["date"]:
                g["rec"] = r
    out = []
    for g in groups.values():
        if len(g["outlets"]) >= min_copies:
            rec = dict(g["rec"])
            rec["copies"], rec["n_outlets"] = g["n"], len(g["outlets"])
            out.append(rec)
    return sorted(out, key=lambda r: (r["date"], r["gkg_id"]))


def rows_for(records, recorded_at=None):
    now = recorded_at or textstore._now()
    docs, mentions = [], []
    for r in records:
        when = _dt.datetime.strptime(r["date"], "%Y%m%d%H%M%S").replace(tzinfo=_dt.timezone.utc)
        doc_id = "gdelt:" + r["gkg_id"]
        countries = sorted({FIPS_TO_ISO.get(c, c) for c in r["countries_fips"]})
        docs.append({"doc_id": doc_id, "source": SOURCE, "kind": "news_record", "url": r["url"], "title": r["title"],
                     "published_at": when, "recorded_at": now, "entity_ids": [], "language": None,
                     "chars": len(r["title"]), "content_hash": None, "raw_kept": False,
                     "meta": {"outlet": r["outlet"], "themes": r["themes"], "orgs": r["orgs"],
                              "countries": countries, "tone": r["tone"],
                              **({"copies": r["copies"], "n_outlets": r["n_outlets"]} if "copies" in r else {})}})
        mentions.append({"mention_id": doc_id + "#title", "doc_id": doc_id, "source": SOURCE, "published_at": when,
                         "recorded_at": now, "entity_id": "geo:%s" % countries[0] if len(countries) == 1 else None,
                         "entity_text": ", ".join(countries) or None, "entity_type": "country",
                         "entity_role": "subject", "what": r["title"][:200], "event_type": r["event_type"],
                         "modality": "view", "places": countries, "evidence": r["title"][:240],
                         "confidence": "low", "extractor": "rule:gdelt-gkg", "extractor_version": "2",
                         "note": "headline only; GDELT carries no article text"})
    return docs, mentions


def event_type_for(themes):
    joined = ";".join(themes or [])
    return next((e for p, e in THEME_EVENT if re.search(p, joined)), "other")


def reextract(version="2"):
    """Re-derive GDELT mentions from the stored themes (no refetch): a newer row
    per mention id, which the views prefer. Returns the count."""
    import json
    con = textstore.view()
    rows = con.execute("SELECT doc_id, title, published_at, meta FROM docs WHERE source = 'gdelt'").fetchall()
    out = []
    for doc_id, title, pub, meta in rows:
        m = json.loads(meta or "{}")
        countries = m.get("countries") or []
        out.append({"mention_id": doc_id + "#title", "doc_id": doc_id, "source": SOURCE, "published_at": pub,
                    "entity_id": "geo:%s" % countries[0] if len(countries) == 1 else None,
                    "entity_text": ", ".join(countries) or None, "entity_type": "country", "entity_role": "subject",
                    "what": (title or "")[:200], "event_type": event_type_for(m.get("themes")), "modality": "view",
                    "places": countries, "evidence": (title or "")[:240], "confidence": "low",
                    "extractor": "rule:gdelt-gkg", "extractor_version": version,
                    "note": "headline only; GDELT carries no article text"})
    with textstore.batch():
        textstore.append("mentions", out)
    return len(out)


def ingest_day(day, step_minutes=60, fetch=None):
    """Fetch one day (sampled every `step_minutes`) and store kept records. Returns the count."""
    if fetch is None:
        from .. import net
        def fetch(u):
            body, _ = net.get(u, timeout=120)
            return body
    n = 0
    for url in file_urls(day, step_minutes):
        try:
            data = fetch(url)
        except Exception:
            continue                    # a missing 15-minute file is common; it is not data
        docs, mentions = rows_for(parse_gkg(data))
        with textstore.batch():
            textstore.append("documents", docs)
            textstore.append("mentions", mentions)
        n += len(docs)
    return n
