"""Small groups of companies saying the same new thing (kaiju/smallgroup.py, event finding round 2)."""
import datetime as dt

from kaiju import dayreader, smallgroup

DAY = dt.date(2024, 6, 24)


def story(phrases, by, n=None, significant=False):
    n = n or sum(by.values())
    return {"what": "phrase", "phrases": phrases, "by_source": by, "significant": significant, "count": n, "of": 900,
            "labels": ["CO%d" % i for i in range(n)], "doc_ids": ["sec:%d" % i for i in range(n)],
            "quotes": [{"company": "CO%d" % i, "quote": "the dealer management system provider was attacked", "doc_id": "sec:%d" % i, "url": None}
                       for i in range(min(n, 3))]}


def test_only_companies_four_or_more_and_a_phrase_of_two_words():
    cdk = story(["dealer management system", "cdk global"], {"sec_8k": 4})
    assert smallgroup.eligible(cdk)
    assert not smallgroup.eligible(story(["dealer management system"], {"sec_8k": 3}))         # three companies
    assert not smallgroup.eligible(story(["state of texas"], {"sec_8k": 4, "doj_press": 1}))  # a press release in it
    assert not smallgroup.eligible(story(["muscle"], {"sec_8k": 5}))                           # one word
    assert not smallgroup.eligible(story(["dealer management system"], {"sec_8k": 12}, significant=True))  # the alarm has it


def test_the_best_at_or_above_the_bar_is_picked_and_laya_down_says_so(monkeypatch):
    a, b = story(["dealer management system"], {"sec_8k": 4}), story(["condensed statement of operations"], {"sec_8k": 5})
    monkeypatch.setattr(smallgroup, "ask", lambda s: [0.58, 0.40])
    got, note = smallgroup.pick([a, b])
    assert got["phrases"] == a["phrases"] and got["group_p"] == 0.58 and got["group_of"] == 2 and note is None
    monkeypatch.setattr(smallgroup, "ask", lambda s: [0.40, 0.30])
    assert smallgroup.pick([a, b]) == (None, None)                    # under the bar: no line
    def down(s):
        raise OSError("refused")
    monkeypatch.setattr(smallgroup, "ask", down)
    got, note = smallgroup.pick([a])
    assert got is None and "not read" in note and "refused" in note
    assert smallgroup.pick([story(["muscle"], {"sec_8k": 5})]) == (None, None)   # nothing eligible: Laya not asked


def test_the_group_line_follows_the_read_line_and_takes_a_rare_line():
    rare = lambda i: {"subject": [], "members": [{"what": "rare", "doc_id": "sec:r%d" % i, "cik": str(i), "company": "C%d" % i}]}
    cdk = story(["dealer management system", "cdk global"], {"sec_8k": 4})
    reader = {"stories": [], "releases": [{"what": "release", "doc_id": "f%d" % i} for i in range(3)], "small": [cdk]}
    found = {"stories": [rare(i) for i in range(1, 12)]}
    got = dayreader.lines(DAY, found=found, reader=reader, read_by=lambda *a, **k: ([], None),
                          group_by=lambda s: (dict(s[0], group_p=0.58), None), fetch=False)
    assert [x["line"] for x in got["lines"]] == ["release"] * 3 + ["rare"] * 3 + ["group"] + ["rare"] * 3
    none = dayreader.lines(DAY, found=found, reader=reader, read_by=lambda *a, **k: ([], None), group_by=lambda s: (None, "Laya down."), fetch=False)
    assert [x["line"] for x in none["lines"]] == ["release"] * 3 + ["rare"] * 7 and none["read_note"] == "Laya down."


def test_a_group_over_filings_already_told_is_not_offered():
    rare = lambda i: {"subject": [], "members": [{"what": "rare", "doc_id": "sec:%d" % i, "cik": str(i), "company": "C%d" % i}]}
    cdk = story(["dealer management system"], {"sec_8k": 4})            # its filings are sec:0 .. sec:3
    seen = []
    def group_by(s):
        seen.append(list(s))
        return None, None
    dayreader.lines(DAY, found={"stories": [rare(0)] + [rare(i) for i in range(10, 20)]}, fetch=False,
                    reader={"stories": [], "releases": [], "small": [cdk]}, read_by=lambda *a, **k: ([], None), group_by=group_by)
    assert seen == [[]]                                                   # sec:0 is a rare line: the group is not offered


def test_a_newly_signed_law_does_not_hang(tmp_path, monkeypatch):
    import threading
    from kaiju import plaw
    from kaiju.textsources import apikeyed
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    plaw.save({"PLAW-114publ113": 888})
    monkeypatch.setattr(apikeyed, "get_json", lambda src, url: {"pages": 41})
    monkeypatch.setattr(apikeyed, "key_for", lambda s: "k")
    got = []
    t = threading.Thread(target=lambda: got.append(plaw.pages("govinfo:PLAW-119publ1", fetch=True)), daemon=True)
    t.start()
    t.join(10)
    assert not t.is_alive() and got == [41] and plaw.pages("PLAW-119publ1") == 41 and plaw.pages("PLAW-114publ113") == 888


def test_a_kept_reading_from_another_checkpoint_is_used_when_the_reader_fails(tmp_path, monkeypatch):
    """Review, 11 December: the reader failing must not throw away a whole kept reading, as with the 8-Ks."""
    from kaiju import readers
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    a = story(["dealer management system"], {"sec_8k": 4})
    smallgroup._save(DAY, {smallgroup.item_key(a): 0.72}, "old-checkpoint")
    monkeypatch.setattr(smallgroup, "checkpoint", lambda: "typed-decisions")

    def down(stories):
        raise readers.ReaderUnavailable("reader down")
    monkeypatch.setattr(smallgroup, "_ask_cp", down)
    got, note = smallgroup.pick([a], day=DAY)
    assert note is None and got["group_p"] == 0.72
    assert smallgroup._load(DAY, None) == {smallgroup.item_key(a): 0.72}      # and the kept file is untouched


def test_one_day_file_never_holds_two_checkpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("KAIJU_DATA", str(tmp_path))
    a, b = story(["dealer management system"], {"sec_8k": 4}), story(["condensed statement of operations"], {"sec_8k": 5})
    smallgroup._save(DAY, {smallgroup.item_key(a): 0.72}, "cp-old")
    monkeypatch.setattr(smallgroup, "checkpoint", lambda: "cp-old")
    monkeypatch.setattr(smallgroup, "_ask_cp", lambda stories: ([0.3] * len(stories), "cp-new"))
    smallgroup.pick([a, b], day=DAY)
    import json
    with open(smallgroup._path(DAY)) as f:
        d = json.load(f)
    assert d["checkpoint"] == "cp-new" and d["scores"] == {smallgroup.item_key(a): 0.3, smallgroup.item_key(b): 0.3}
