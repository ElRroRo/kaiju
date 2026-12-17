"""Phrase contrast: finds the common subject, ignores template copies and boilerplate, and is deterministic. Pure ASCII."""
from kaiju import contrast as c

W = ("amber basin cedar delta ember fjord glade harbor island jungle kettle lagoon meadow nickel orchard pepper quarry "
     "river saddle timber umbrella valley willow yellow zephyr anchor bridge candle dragon engine").split()
FILL = "The Company provides updates on its programs and continues to enroll patients in its study. "


def _own(i):
    """Wording only this filing has, so that no two are near-copies (seeded, the same in every run)."""
    import random
    r = random.Random(i)
    return " ".join(r.choice(W) for _ in range(60)) + ". "


def _ord(n):
    return {"o%02d" % i: FILL + "Programme " + _own(i + 50) + "Cash is sufficient to fund operations." for i in range(n)}


def _burst(n):
    return {"b%02d" % i: FILL + "Programme " + _own(i) + "The Company held %s of its deposits at Northfield Trust Bank, which "
            "was closed by regulators on Friday." % ("most some none part".split()[i % 4]) for i in range(n)}


def test_the_common_subject_comes_first_and_in_full():
    t = c.phrase_table(_burst(20), _ord(40))
    top = [r["phrase"] for r in t["phrases"]]
    assert "northfield trust bank" in top[0]
    assert not any(p in ("northfield", "trust bank", "northfield trust") for p in top)      # folded into the longer wording
    r = t["phrases"][0]
    assert r["in_ordinary"] == 0 and r["in_group"] == r["of_group"] == t["distinct"]


def test_copies_of_one_template_count_once():
    base = ("On the date first written above the trust reported that the servicer delivered its assessment of compliance "
            "together with the attestation report of the registered public accounting firm for the platform in question. ") * 3
    group = {"t%02d" % i: "=== 8-K d%06d.htm ===\n" % i + base for i in range(30)}
    assert len(c.collapse(group)) == 1
    assert c.phrase_table(group, _ord(20))["phrases"] == []                # one voice is not a pattern


def test_ordinary_days_give_nothing_special():
    o = _ord(60)
    group = {k: o[k] for k in list(o)[:12]}
    t = c.phrase_table(group, {k: v for k, v in o.items() if k not in group})
    assert all(r["in_group"] < 6 for r in t["phrases"])


def test_quotes_are_whole_sentences_one_per_company_in_time_order():
    g = _burst(8)
    meta = {d: {"company": "Co %d" % (i % 4), "published_at": "2019-05-%02dT12:00:00Z" % (20 - i), "url": "u"} for i, d in enumerate(sorted(g))}
    t = c.describe(g, _ord(30), meta)
    q = t["quotes"]
    assert 1 <= len(q) <= 4 and len({x["company"] for x in q}) == len(q)
    assert [x["published_at"] for x in q] == sorted(x["published_at"] for x in q)
    assert all("Northfield Trust Bank" in x["quote"] and x["quote"] in " ".join(g[x["doc_id"]].split()) for x in q)


def test_same_input_same_output_whatever_the_order():
    g, o = _burst(15), _ord(30)
    a = c.describe(g, o, {})
    b = c.describe(dict(reversed(list(g.items()))), dict(reversed(list(o.items()))), {})
    assert a == b


def test_short_notices_that_share_only_legal_wording_are_not_copies():
    legal = "The information in this item is furnished and shall not be incorporated by reference in any filing. "
    group = {"n%02d" % i: legal + "Alpha %s is aware of the closure of the bank. %s" % (W[i], _own(i)[:90]) for i in range(20)}
    assert len(c.collapse(group)) == 20


def test_dates_and_figures_split_phrases_and_curly_apostrophes_join_words():
    p = c.phrases("On May 10, 2021, the Audit Committee met. The Company\u2019s warrants were $4.5 million of liabilities.")
    assert "audit committee met" in p and "company's warrants" in p
    assert not any("may" in x.split() and "audit" in x for x in p) and not any("were million" in x for x in p)


def test_sentences_keep_company_names_and_initials_whole():
    t = ('=== 8-K d1.htm ===\nOn September 5, 2018, Acme Stores, Inc. (the "Company") entered into a Credit Agreement. The Company paid '
         '$5 million\nto Bank of America, N.A. It ended.\n\nThe 35th Annual J.P. Morgan Conference is in the U.S. Capitol. Shown by Acme Inc. The rest followed.')
    assert list(c.sentences(t)) == [
        'On September 5, 2018, Acme Stores, Inc. (the "Company") entered into a Credit Agreement.',
        "The Company paid $5 million to Bank of America, N.A.", "It ended.",
        "The 35th Annual J.P. Morgan Conference is in the U.S. Capitol.", "Shown by Acme Inc.", "The rest followed."]
    assert list(c.sentences("")) == [] == list(c.sentences(None))


def test_different_sentences_are_quoted_first():
    s = "The agency is reopening the record of this rulemaking to provide an additional thirty days for public comment."
    group = {"a": s, "b": s.replace("reopening", "re-opening"), "c": "Comment on the rulemaking may be sent to a different office in the capital by mail only."}
    q = c.quotes(group, {}, {"phrases": [{"phrase": "rulemaking"}]})
    assert len(q) == 2 and "c" in {x["doc_id"] for x in q}                   # an office's repeated notice is shown once
    meta = {d: {"company": "Company " + d} for d in group}
    assert len(c.quotes(group, meta, {"phrases": [{"phrase": "rulemaking"}]})) == 3         # companies may say the same
    two = c.quotes(group, meta, {"phrases": [{"phrase": "rulemaking"}]}, limit=2)
    assert "c" in {x["doc_id"] for x in two}


def test_ties_choose_among_equally_good_sentences():
    body = ("The merger agreement with Bright Harbor Holdings was signed on Monday and includes a price adjustment of five percent. "
            "The merger agreement was signed at the company's office. "
            "The merger agreement, which the board of directors had approved on Friday after a long review by its advisers, was signed at the office in the city on Monday.")
    group, table = {"x": body}, {"phrases": [{"phrase": "merger agreement"}]}
    pick = {t: c.quotes(group, {}, table, tie=t)[0]["quote"] for t in c.TIES}
    assert "price adjustment" in pick["earliest"]
    assert pick["shortest"] == "The merger agreement was signed at the company's office."
    assert pick["longest"].startswith("The merger agreement, which the board")
    assert c.quotes(group, {}, table)[0]["quote"] == pick["shortest"]       # the day reader's rule is unchanged


def test_a_story_quotes_the_earliest_of_equally_good_sentences(monkeypatch):
    seen = {}
    real = c.quotes
    monkeypatch.setattr(c, "quotes", lambda *a, **k: seen.update(k) or real(*a, **k))
    c.describe(_burst(8), _ord(30), {})
    assert seen["tie"] == "earliest"


def test_near_copies_show_their_opening_sentences_instead_of_nothing():
    text = ("Item 1.03 Bankruptcy or Receivership. The information set forth in Item 8.01 is incorporated by reference herein. "
            "Departure of Directors or Certain Officers; Election of Directors; Appointment of Certain Officers. On September 16, 2013, the Colorado Partnership filed a voluntary petition under Chapter 11 in the court. "
            "The Partnership continues to operate its business as a debtor in possession under the court's supervision.")
    group = {"p%02d" % i: text.replace("the Colorado", "the Colorado %d" % i) for i in range(8)}
    meta = {d: {"company": "Partnership " + d, "published_at": "2013-09-16T12:00:00Z", "url": "u"} for d in group}
    t = c.describe(group, _ord(30), meta)
    assert t["distinct"] < 3 and not t["phrases"] and t["quotes"]
    assert "voluntary petition" in t["quotes"][0]["quote"] or "debtor in possession" in t["quotes"][0]["quote"]
    assert len(t["quotes"]) <= 3 and len({q["quote"] for q in t["quotes"]}) == len(t["quotes"])
    assert "opening sentences" in t["note"]
    assert not any("incorporated by reference" in q["quote"] or q["quote"].startswith("Departure of") for q in t["quotes"])
    assert c.openings({}, {}) == [] and c.openings({"a": ""}, {}) == []


def test_present_is_exactly_the_wanted_part_of_phrases():
    import random
    r = random.Random(5)
    vocab = ["bank", "silicon", "valley", "the", "of", "drug", "recall", "fails", "to", "deposit", "and", "company's", "trial", "merger", "tax", "cut", "agreement", "is", "cost"]
    for k in range(60):
        texts = [" ".join(r.choice(vocab) + r.choice(["", "", ",", ". ", "; ", "\n\n", " 5.2% ", " (x) "]) for _ in range(r.randint(5, 400))) for _ in range(6)]
        wanted = {p for t in texts[:3] for p in c.phrases(t) if r.random() < 0.3}
        idx = c.lookup(wanted)
        for t in texts:
            assert c.present(t, idx) == c.phrases(t) & wanted
    long = "the bank merger agreement. " * 3000                      # beyond the word budget
    assert c.present(long, c.lookup(c.phrases(long))) == c.phrases(long)
    assert c.present("anything at all", {}) == set()
