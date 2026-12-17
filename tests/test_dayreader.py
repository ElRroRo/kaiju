"""The day reader: shared new wording ranks, batches and everyday words do not, releases are ordered, lines have fixed slots. Pure ASCII."""
import collections
import datetime as dt

from kaiju import answer, dayreader, skeleton, textstore

DAY = dt.date(2019, 5, 15)
ASOF = answer.end_of_day(DAY)


def _world(monkeypatch, n=40, hit=12):
    recs = [{"doc_id": "sec:a%02d" % i, "source": "sec_8k", "cik": str(i), "company": "Company %02d" % i, "ny_day": DAY} for i in range(n)]
    text = {}
    for i in range(n):
        own = "Net loss attributable to holders. Aa%s%s reports usual business. " % (chr(97 + i % 26) * 3, chr(97 + i // 26) * 4)
        text["sec:a%02d" % i] = own + ("The Harborview Clearing Agency failure affects our deposits at the agency. " if i < hit else "Net loss attributable to holders. ")
    monkeypatch.setattr(dayreader, "_sec_texts", lambda rows, fetch: {r["doc_id"]: text[r["doc_id"]] for r in rows if r["doc_id"] in text})
    return lambda lo, hi, as_of, **k: [r for r in recs if lo <= r["ny_day"] <= hi]


def _p(i, source, title, kind="press_release", office=None, text="", comps=()):
    return {"doc_id": "%s:%s" % (source, i), "source": source, "kind": kind, "title": title, "url": "u", "published_at": "2019-05-15T20:00:00",
            "office": office or "%s:%s" % (source, i), "offices": len(comps), "components": list(comps), "text": title + ". " + text}


OLD = [_p("o%d" % i, "federal_register", "Agency notice on paperwork", "Notice") for i in range(150)]
EVERYDAY = set().union(*(dayreader.PHRASES(t) for t in ("Net loss attributable to holders.", "reports usual business.", "plant", "town", "deposits")))
REFS = [(2000, collections.Counter({p: 400 for p in EVERYDAY}))]


def test_shared_new_wording_is_the_story_and_everyday_words_and_batches_are_not(monkeypatch):
    rows = _world(monkeypatch)
    press = [_p("fed1", "fed_press", "Statement on Harborview Clearing Agency", "monetary", text="The Harborview Clearing Agency failure is contained.")]
    press += [_p("fr%d" % i, "federal_register", "Certain Steel Nails From Freedonia", "Notice", office="Commerce", text="Certain steel nails review") for i in range(12)]
    r = dayreader.read(DAY, ASOF, refs=REFS, rows=rows, press=press, old=OLD)
    s = r["stories"][0]
    assert s["significant"] and "harborview clearing agency" in " ".join(s["phrases"]) and s["by_source"] == {"sec_8k": 12, "fed_press": 1}
    assert s["quotes"][0]["source"] == "fed_press" and len(s["doc_ids"]) == 13
    said = " ".join(p for x in r["stories"] for p in x["phrases"])
    assert "steel nails" not in said and "net loss" not in said and "usual business" not in said
    assert r["releases"][0]["doc_id"] == "fed_press:fed1" and r["releases"][0]["echoed_by"] == 12


def test_near_copies_count_once(monkeypatch):
    recs = [{"doc_id": "sec:t%d" % i, "source": "sec_8k", "cik": str(i), "company": "Trust %d" % i, "ny_day": DAY} for i in range(30)]
    same = "The servicing advance dispute with Quillfeather Bank continues and distributions are delayed until the court decides the matter in full. " * 5
    monkeypatch.setattr(dayreader, "_sec_texts", lambda rows, fetch: {r["doc_id"]: same for r in rows})
    r = dayreader.read(DAY, ASOF, refs=REFS, rows=lambda lo, hi, as_of, **k: [x for x in recs if lo <= x["ny_day"] <= hi], press=[], old=OLD)
    assert r["stories"] == []                                # one law firm's template is one voice


def test_releases_acts_first_routine_last_and_copies_once():
    press = [_p(1, "federal_register", "National Hepatitis Testing Day, 2019", "Presidential Document"), _p(2, "treasury_press", "Remarks by the Secretary in Houston"),
             _p(3, "fed_press", "Board proposes cap on interchange fees", "banking_regulation"), _p(4, "doj_press", "Man sentenced for theft", comps=["USAO - Ohio", "FBI", "ATF"]),
             _p(5, "doj_press", "Five banks agree to guilty pleas", comps=["Office of the Attorney General"]),
             _p(6, "doj_press", "Five Banks Agree to Guilty Pleas", comps=["Office of the Attorney General"])]
    got = [r["doc_id"] for r in dayreader._releases({}, press, OLD, REFS)]
    assert got == ["fed_press:3", "doj_press:5", "treasury_press:2", "federal_register:1"]


def test_fda_stands_after_the_money_authorities_and_before_proclamations_and_companies_lift_it():
    press = [_p(1, "federal_register", "Proclamation on the tariff", "Presidential Document"), _p(2, "fda_press", "FDA recalls peanut paste nationwide"),
             _p(3, "treasury_press", "Treasury sanctions a shipping network"), _p(4, "fda_press", "FDA Roundup: May 15, 2019", "roundup"),
             _p(5, "fda_press", "FDA remarks on a drug plan", "statement")]
    got = [r["doc_id"] for r in dayreader._releases({}, press, OLD, REFS)]
    assert got == ["treasury_press:3", "fda_press:2", "federal_register:1", "fda_press:4", "fda_press:5"]
    us = {("sec_8k", str(i)): {"type": "sec_8k", "phrases": dayreader.PHRASES("Our peanut paste nationwide recall: FDA recalls peanut paste nationwide.")} for i in range(3)}
    r = dayreader._releases(us, press, OLD, REFS)[0]
    assert r["doc_id"] == "fda_press:2" and r["echoed_by"] == 3


def test_lines_have_fixed_slots_and_one_rare_line_per_company():
    rare = lambda i, cik: {"subject": [], "members": [{"what": "rare", "doc_id": "sec:r%d" % i, "cik": cik, "company": "C" + cik}]}
    burst = lambda i, sig: {"subject": ["b%d" % i], "members": [{"what": "burst", "significant": sig, "doc_ids": ["sec:b%d" % i]}]}
    found = {"stories": [burst(1, True), burst(2, False), rare(1, "1"), rare(2, "1"), burst(3, True), burst(4, True)] + [rare(i, str(i)) for i in range(3, 12)]}
    ph = lambda i, sig: {"what": "phrase", "significant": sig, "doc_ids": ["sec:p%d" % i, "sec:b3"] if i == 1 else ["sec:p%d" % i]}
    reader = {"stories": [ph(1, True), ph(2, False)], "releases": [{"what": "release", "doc_id": "f%d" % i} for i in range(5)]}
    got = dayreader.lines(DAY, found=found, reader=reader, read_by=lambda *a, **k: ([], None))["lines"]
    assert [x["line"] for x in got] == ["phrase", "burst", "burst", "release", "release", "release", "rare", "rare", "rare", "rare"]
    assert [x["subject"] for x in got[1:3]] == [["b1"], ["b4"]]          # b3 is the phrase story's own filings; b2 is not significant
    assert [x["members"][0]["company"] for x in got[6:]] == ["C1", "C3", "C4", "C5"]


def test_reference_keeps_shared_phrases_and_press_respects_as_of(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    import duckdb
    f = str(tmp_path / "q.parquet")
    duckdb.connect().execute("COPY (SELECT 'a'||i AS accession, 'ok' AS status, 'The Marlowe tariff applies. Plant x'||chr((97+i)::INT) AS text FROM range(5) t(i)) TO '%s' (FORMAT parquet)" % f)
    monkeypatch.setattr(dayreader.filing_text, "quarter_file", lambda q, fetch=True: f)
    n, d = dayreader.reference("2019Q1")
    assert n == 5 and d["marlowe tariff applies"] == 5 and not [p for p in d if d[p] < 2]
    monkeypatch.setattr(dayreader.filing_text, "quarter_file", lambda q, fetch=True: None)
    assert dayreader.reference("2019Q1")[0] == 5 and dayreader.reference("2018Q1") is None      # stored; not to be had
    textstore.append("documents", [{"doc_id": "fed_press:%d" % i, "source": "fed_press", "kind": "monetary", "title": "t%d" % i,
                                    "published_at": "2019-05-15T%02d:00:00Z" % h, "meta": {}} for i, h in ((1, 14), (2, 22))])
    noon = dt.datetime(2019, 5, 15, 16, tzinfo=dt.timezone.utc)
    assert [p["title"] for p in dayreader._press(answer.end_of_day(dt.date(2019, 5, 14)), ASOF, noon)] == ["t1"]


def test_the_feds_decision_is_listed_and_never_anyones_wording(tmp_path, monkeypatch):
    from kaiju import settings
    import gzip, os
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(settings, "load", lambda: {})
    day = dt.date(2022, 6, 15)
    when = dt.datetime(2022, 6, 15, 18, 0, tzinfo=dt.timezone.utc)

    def doc(i, kind, title, when):
        return {"doc_id": i, "source": "fed_text", "kind": kind, "url": "u" + i, "title": title, "published_at": when, "entity_ids": [], "language": "en", "chars": 5, "content_hash": i,
                "raw_kept": True, "meta": "{}"}
    textstore.append("documents", [doc("fed:monetary20220615a", "fomc_statement", "Federal Reserve issues FOMC statement", when), doc("fed:minutes1", "fomc_minutes", "Minutes", when),
                                   doc("fed:late", "fomc_statement", "Too late", when + dt.timedelta(days=1))])
    os.makedirs(tmp_path / "text" / "cache" / "fed")
    with gzip.open(tmp_path / "text" / "cache" / "fed" / "monetary20220615a.txt.gz", "wt") as f:
        f.write("short\n" + "The Committee decided to raise the target range for the federal funds rate to 1-1/2 to 1-3/4 percent and expects further increases. " * 2)
    got = dayreader._policy(answer.end_of_day(dayreader.before(day, 1)), answer.end_of_day(day), None)
    assert [p["kind"] for p in got] == ["fomc_statement"] and "target range for the federal funds rate" in got[0]["text"]
    none = collections.defaultdict(collections.Counter)
    ranked = dayreader._rank({}, got, {p["doc_id"]: set() for p in got}, none, [])
    assert ranked[0]["echoed_by"] == 0 and ranked[0]["order"] == 0 and dayreader._admit(got[0])
    # kept out of alpha 1 (it was named after a spent list); admitted in December 2026 with list 5 written first
    assert dayreader._admit({"source": "doj_press", "components": ["Antitrust Division"], "kind": "press_release"})
    assert not dayreader._admit({"source": "doj_press", "components": ["USAO - Texas, Southern"], "kind": "press_release"})


def test_a_statement_the_press_section_already_holds_is_not_listed_twice(tmp_path, monkeypatch):
    from kaiju import settings
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    monkeypatch.setattr(settings, "load", lambda: {})
    when = dt.datetime(2005, 9, 20, 18, 0, tzinfo=dt.timezone.utc)
    old = "https://www.federalreserve.gov/boarddocs/press/monetary/2005/20050920/"
    textstore.append("documents", [{"doc_id": "fed:x", "source": "fed_text", "kind": "fomc_statement", "url": old, "title": "FRB: Press Release--FOMC statement", "published_at": when,
                                    "entity_ids": [], "language": "en", "chars": 5, "content_hash": "x", "raw_kept": True, "meta": "{}"}])
    lo, hi = answer.end_of_day(dt.date(2005, 9, 19)), answer.end_of_day(dt.date(2005, 9, 20))
    twin = [{"source": "fed_press", "url": "https://www.federalreserve.gov/boarddocs/press/monetary/2005/20050920/default.htm"}]
    assert len(dayreader._policy(lo, hi, None)) == 1
    assert dayreader._policy(lo, hi, None, twin) == []
    other = [{"source": "fed_press", "url": "https://www.federalreserve.gov/newsevents/pressreleases/enforcement20050920a.htm"}, {"source": "treasury_press", "url": old}]
    assert len(dayreader._policy(lo, hi, None, other)) == 1


def test_new_official_acts_are_ordered_by_authority_and_scale_and_routine_ones_wait():
    o = dayreader._order
    big = {"source": "fdic_failures", "kind": "bank_failure", "title": "A BANK", "assets_thousands": 2_000_000}
    small = dict(big, assets_thousands=50_000)
    law = {"source": "govinfo", "kind": "PLAW", "title": "Pension Protection Act of 2006"}
    post = dict(law, title="To designate the facility of the United States Postal Service located at 1 Main Street as the J. Doe Post Office")
    cartel = {"source": "doj_press", "kind": "press_release", "components": ["Antitrust Division"], "title": "Nine Manufacturers Agree to Plead Guilty to Price Fixing"}
    plea = {"source": "doj_press", "kind": "press_release", "components": ["Criminal Division"], "title": "Man Pleads Guilty to Visa Fraud"}
    firm = dict(plea, title="Bank Agrees to Pay $160 Million and Pleads Guilty")
    rule = {"source": "federal_register", "kind": "Rule", "title": "Capital Requirements", "significant": True}
    assert o(big) < o(law) < o(cartel) < o(firm) <= o(rule) < o(small) < o(plea)
    assert o(post) == o(law) + 3 and dayreader._admit(rule) and not dayreader._admit(dict(rule, significant=False))
    assert o(dict(plea, title="Federal Jury Convicts Boise Man")) == o(plea)
    assert o(dict(plea, title="Salesman Pleads Guilty to Evading Taxes on $1.5 Million")) == o(plea)


def test_one_kind_takes_at_most_two_release_lines_while_others_wait():
    laws = [{"doc_id": "govinfo:%d" % i, "source": "govinfo", "kind": "PLAW", "title": ["Farm Credit Act", "Coast Guard Authorization Act", "Water Resources Development Act",
                                                                           "Veterans Benefits Act", "Highway Funding Extension Act"][i],
             "url": "", "published_at": "2018-12-21T23:59:59", "text": "x"} for i in range(5)]
    other = [{"doc_id": "tre:1", "source": "treasury_press", "kind": "statement_or_remarks", "title": "Statement on sanctions",
              "url": "", "published_at": "2018-12-21T12:00:00", "text": "y"}]
    none = collections.defaultdict(collections.Counter)
    got = dayreader._rank({}, laws + other, {p["doc_id"]: set() for p in laws + other}, none, [])
    assert [r["source"] for r in got[:3]] == ["govinfo", "govinfo", "treasury_press"] and len(got) == 6


def test_the_cap_on_one_kind_leaves_the_older_kinds_as_they_were():
    fed = [{"doc_id": "fed:%d" % i, "source": "fed_press", "kind": "banking_regulation", "title": t, "url": "",
            "published_at": "2020-06-25T16:30:00", "text": "x"} for i, t in enumerate(["Volcker rule changes", "Swap margin amendments", "Stress test results"])]
    fed.append({"doc_id": "tre:1", "source": "treasury_press", "kind": "press_release", "title": "Treasury sanctions", "url": "",
                "published_at": "2020-06-25T12:00:00", "text": "y"})
    none = collections.defaultdict(collections.Counter)
    got = dayreader._rank({}, fed, {p["doc_id"]: set() for p in fed}, none, [])
    assert [r["doc_id"] for r in got] == ["fed:0", "fed:1", "fed:2", "tre:1"]


def test_the_filing_read_as_most_serious_follows_the_three_rarest_and_never_repeats_a_company():
    rare = lambda i, cik: {"subject": [], "members": [{"what": "rare", "doc_id": "sec:r%d" % i, "cik": cik, "company": "C" + cik}]}
    found = {"stories": [rare(i, str(i)) for i in range(1, 12)], "as_of": "2019-05-15T23:59:59-04:00"}
    reader = {"stories": [], "releases": [{"what": "release", "doc_id": "f%d" % i} for i in range(3)]}
    read = lambda c, d: {"doc_id": d, "cik": c, "company": "R" + c, "code": "8.01", "kind": "other_events", "source": "sec_8k",
                         "ny_day": "2019-05-15", "read_rank": 1, "of": 300, "size_mult": 1.0, "score": 5.0}
    asked = []
    def read_by(day, as_of, fetch=True):
        asked.append((day, as_of))
        return [read("2", "sec:x2"), read("11", "sec:r11"), read("71", "sec:x71")], None
    got = dayreader.lines(DAY, found=found, reader=reader, read_by=read_by, fetch=False)
    assert [x["line"] for x in got["lines"]] == ["release"] * 3 + ["rare"] * 3 + ["read"] + ["rare"] * 3
    # C2 is already on the list, so it is not read again; C11's rare filing was below the tenth line, so it can be read
    assert [x["members"][0]["company"] for x in got["lines"][3:]] == ["C1", "C2", "C3", "R11", "C4", "C5", "C6"]
    assert asked[0][1].hour == 23
    down = dayreader.lines(DAY, found=found, reader=reader, read_by=lambda *a, **k: ([], "Laya could not be reached."), fetch=False)
    assert [x["line"] for x in down["lines"]] == ["release"] * 3 + ["rare"] * 7 and down["read_note"] == "Laya could not be reached."
    dated = dayreader.lines(DAY, found=dict(found, as_of="2019-05-15"), reader=reader, read_by=read_by, fetch=False)
    assert asked[-1][1] == answer.end_of_day(DAY) and len(dated["lines"]) == 10     # a date-only as_of means the day's end


def test_review_fixes_divisions_renewals_and_one_line_a_bank_failure():
    o = dayreader._order
    talk = {"source": "doj_press", "kind": "press_release", "components": ["Antitrust Division"], "title": "Assistant Attorney General Delivers Remarks at a Conference"}
    case = dict(talk, title="Nine Manufacturers Agree to Plead Guilty to Price Fixing")
    assert o(talk) == o(case) + 3
    assert dayreader._admit({"source": "doj_press", "components": ["ENRD - Environmental Crimes Section"], "kind": "press_release"})
    assert dayreader._admit({"source": "doj_press", "components": ["National Fraud Enforcement Division"], "kind": "press_release"})
    eo = {"source": "federal_register", "kind": "Presidential Document", "title": "Imposing Sanctions on Certain Persons"}
    renew = dict(eo, title="Continuation of the National Emergency With Respect to Somalia")
    named = dict(eo, title="Designating a Foreign Terrorist Organization")
    assert o(renew) == o(eo) + 3 and o(named) == o(eo)           # only the yearly renewal waits; naming is not ceremony here
    def doc(i, source, title, assets=0, kind="press_release"):
        return {"doc_id": "d%d" % i, "source": source, "kind": kind, "title": title, "url": "", "published_at": "2023-03-10T23:00:00+00:00",
                "text": title, "assets_thousands": assets}
    svb_press = doc(1, "fdic_press", "FDIC Creates a Deposit Insurance National Bank of Santa Clara to Protect Insured Depositors of Silicon Valley Bank")
    svb = doc(2, "fdic_failures", "SILICON VALLEY BANK (SANTA CLARA, CA, CERT 24735)", 209_000_000, "bank_failure")
    other = doc(3, "fdic_failures", "SIGNATURE BANK (NEW YORK, NY, CERT 57053)", 110_000_000, "bank_failure")
    tiny_press = doc(4, "fdic_press", "FDIC Approves the Assumption of Deposits of Small Town Bank of Ohio")
    tiny = doc(5, "fdic_failures", "SMALL TOWN BANK OF OHIO (OHIO, OH, CERT 1)", 40_000, "bank_failure")
    items = [svb_press, svb, other, tiny_press, tiny]
    none = collections.defaultdict(collections.Counter)
    got = [r["doc_id"] for r in dayreader._rank({}, items, {p["doc_id"]: set() for p in items}, none, [])]
    # the failure record keeps its tier for a large bank and the FDIC's release of it waits out; for a small bank the
    # FDIC's release ranks first and the record is the one dropped; another bank's failure is never touched
    assert got == ["d2", "d3", "d4"]


def test_as_of_may_be_a_date_a_string_or_a_time_without_a_zone():
    day = dt.date(2024, 1, 8)
    end = answer.end_of_day(day)
    assert dayreader._as_of(None, day) == end and dayreader._as_of(dt.date(2024, 1, 15), day) == end
    assert dayreader._as_of("2024-01-05", day) == answer.end_of_day(dt.date(2024, 1, 5))
    assert dayreader._as_of(dt.datetime(2024, 1, 8, 12, 0), day) == dt.datetime(2024, 1, 8, 12, 0, tzinfo=dt.timezone.utc)
    assert dayreader._as_of("2024-01-08T12:00:00", day).tzinfo is not None



def test_a_release_the_phrase_line_already_tells_is_not_shown_again():
    # SVB, 10 March 2023: the phrase line was the FDIC's release, and the first release line was the same release
    phrase = {"significant": True, "doc_ids": ["fdic_press:svb", "sec:a", "sec:b"], "members": [{"what": "phrase", "doc_id": "fdic_press:svb"}]}
    reader = {"stories": [phrase], "releases": [{"what": "release", "doc_id": d} for d in ("fdic_press:svb", "f1", "f2", "f3")]}
    got = dayreader.lines(DAY, found={"stories": []}, reader=reader, read_by=lambda *a, **k: ([], None), fetch=False)
    assert [(x["line"], x.get("doc_id")) for x in got["lines"]] == [("phrase", None), ("release", "f1"), ("release", "f2"), ("release", "f3")]


def test_a_long_law_ranks_first_and_a_short_one_waits():
    # 18 December 2015: the 888-page omnibus and a 2-page act, signed the same day, used to tie at tier 1
    law = lambda pages, title="Consolidated Appropriations Act, 2016": {"source": "govinfo", "kind": "PLAW", "title": title, "pages": pages}
    treasury = {"source": "treasury_press", "kind": "press_release", "title": "Announcement of Treasury Sanctions"}
    o = dayreader._order
    assert o(law(888)) < o(law(60)) < o(treasury) <= o(law(None)) < o(law(2, "Billy Frank Jr. Tell Your Story Act"))
    assert o(law(2)) == o(law(None)) + 3


def test_the_honorable_mentions_are_the_next_companies_read_and_leave_the_ten_lines_as_they_were(monkeypatch):
    rare = lambda i, cik: {"subject": [], "members": [{"what": "rare", "doc_id": "sec:r%d" % i, "cik": cik, "company": "C" + cik}]}
    found = {"stories": [rare(i, str(i)) for i in range(1, 12)], "as_of": "2019-05-15T23:59:59-04:00"}
    reader = {"stories": [], "releases": [{"what": "release", "doc_id": "f%d" % i} for i in range(3)]}
    read = lambda c, d: {"doc_id": d, "cik": c, "company": "R" + c, "code": "8.01", "kind": "other_events", "source": "sec_8k",
                         "ny_day": "2019-05-15", "read_rank": 1, "of": 300, "size_mult": 1.0, "score": 5.0}
    order = [read("2", "sec:x2"), read("11", "sec:r11"), read("71", "sec:x71"), read("72", "sec:x72"), read("4", "sec:x4"),
             read("73", "sec:x73"), read("74", "sec:x74"), read("75", "sec:x75"), read("76", "sec:x76")]
    asked = []

    def read_by(day, as_of, fetch=True):
        asked.append(as_of)
        return list(order), None
    got = dayreader.lines(DAY, found=found, reader=reader, read_by=read_by, fetch=False)
    assert len(asked) == 1                                       # one reading serves the read line and the mentions
    # C2 and C4 are on the ten as rare filings and R11 is the read line: the five are the next companies in the order
    assert [x["members"][0]["company"] for x in got["mentions"]] == ["R71", "R72", "R73", "R74", "R75"]
    assert {x["line"] for x in got["mentions"]} == {"mention"} and got["read_note"] is None
    monkeypatch.setattr(dayreader, "MENTIONS", 0)
    alone = dayreader.lines(DAY, found=found, reader=reader, read_by=read_by, fetch=False)
    key = lambda x: (x["line"], x.get("doc_id") or x["members"][0]["doc_id"])
    assert alone["mentions"] == [] and [key(x) for x in alone["lines"]] == [key(x) for x in got["lines"]]   # the ten unchanged
    down = dayreader.lines(DAY, found=found, reader=reader, read_by=lambda *a, **k: ([], "Laya could not be reached."), fetch=False)
    assert down["mentions"] == [] and down["read_note"] == "Laya could not be reached."
    calls = []

    def breaks_second_time(day, as_of, fetch=True):                 # the reading fails only when the mentions ask
        calls.append(1)
        if len(calls) > 1:
            raise RuntimeError("the reader broke")
        return list(order), None
    monkeypatch.setattr(dayreader, "MENTIONS", 5)
    monkeypatch.setattr(dayreader, "_read_lines", (lambda f: lambda *a, **k: f(*a[:7], breaks_second_time))(dayreader._read_lines))
    hurt = dayreader.lines(DAY, found=found, reader=reader, read_by=read_by, fetch=False)
    assert [key(x) for x in hurt["lines"]] == [key(x) for x in got["lines"]] and hurt["mentions"] == []
    assert hurt["read_note"] == "The honorable mentions could not be read."
