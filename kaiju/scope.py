"""Which text Kaiju shows and fetches (owner, 23 November 2026): US text only in the alpha, and every number.

Foreign and global text is paused (its nightly jobs do not run) and hidden (no page or agent tool shows it), never
deleted. One setting, `text_scope` in `kaiju.local.json`, brings it all back: "us" (the default) or "all". Numeric sources
are not touched by it, so the trap of a `sources` block (which switches off every source it does not list that is off by
default) is never set. Pure ASCII.
"""
from . import settings

US_TEXT = frozenset((
    "sec_8k", "sec_periodic", "federal_register", "doj_press", "clinicaltrials", "openfda", "congress", "courtlistener",
    "usgs_quakes", "fed_text", "yahoo_actions", "govinfo", "usitc_hts", "fda_press", "fdic_press", "fdic_failures", "fed_press",
    "treasury_press", "regulations"))
# Paused and hidden. Listed so that a new source has to be put on one side or the other: a test fails otherwise.
OTHER_TEXT = frozenset((
    "dart", "dart_snapshot", "infofin", "legislation_uk", "eurlex", "statcan", "ted", "ecb_speeches", "xbrl_org", "cbs_speeches",
    "europarl", "boe_text", "boc_text", "companies_house", "edinet", "gdelt", "wikipedia_events", "fdic_failed_banks"))
# Speeches of every central bank: hidden, except those by Fed officials. Still fetched, because that is how the Fed's come.
MIXED = "bis_speeches"
FED = "inst:us-fed"
# Source ids of the capture jobs (a job's source can carry another name than its documents' source).
CAPTURE_US = US_TEXT | {"sec_edgar", "yahoo", MIXED}


def text_scope():
    v = settings.load().get("text_scope")
    return v if v in ("us", "all") else "us"


def us_only():
    return text_scope() == "us"


def job_paused(source_id):
    """A capture job whose source is out of scope."""
    return us_only() and source_id not in CAPTURE_US


def visible_source(source):
    """A source whose documents are shown as a whole. `bis_speeches` is not one: only its Fed speeches are."""
    return not us_only() or source in US_TEXT


def _quoted(names):
    return ", ".join("'%s'" % n for n in sorted(names))


def document_sql(alias=""):
    """A condition on a documents row."""
    a = alias + "." if alias else ""
    return "(%ssource IN (%s) OR (%ssource = '%s' AND list_contains(%sentity_ids, '%s')))" % (a, _quoted(US_TEXT), a, MIXED, a, FED)


def mention_sql(alias=""):
    """A condition on a mentions row: a Fed speech is known from its document."""
    a = alias + "." if alias else ""
    return ("(%ssource IN (%s) OR (%ssource = '%s' AND %sdoc_id IN (SELECT doc_id FROM raw_documents WHERE source = '%s' "
            "AND list_contains(entity_ids, '%s'))))" % (a, _quoted(US_TEXT), a, MIXED, a, MIXED, FED))
