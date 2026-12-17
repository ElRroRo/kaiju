"""What a group of filings says that ordinary ones do not (snapshot plan 4.3). No model, no randomness.

Phrases of one to four words are counted once per filing (a filing that says "deposit" forty times counts once),
in the group and in an ordinary comparison group. A phrase's score is its log odds against the ordinary group
times the square root of the number of filings that carry it: common in the group, rare elsewhere, and carried
by many. Near-identical filings (a law firm's template sent for thirty trusts) count as one. Shorter phrases
that only appear inside a longer one are folded into it.

The result describes; it does not say why. Pure ASCII by project convention.
"""
import collections
import functools
import math
import re

WORD = re.compile(r"[a-z][a-z'&-]*[a-z]|[a-z]")
HEAD = re.compile(r"^=== .*===\s*$", re.M)          # "=== 8-K d123.htm ===": our own separator, not the filing's words
END = re.compile(r"[.!?][\"')\]\u201d\u2019]*(\s+)(?=[A-Z0-9\"'(\[$\u201c])|(\n[ \t]*\n\s*)")
# A full stop after one of these ends a word, not a sentence (the list the trained model's sentences are cut with).
ABBREV = set("""inc corp co ltd llc lp plc no nos mr mrs ms dr jr sr st vs etc approx dept est fig jan feb mar apr jun jul aug sep sept oct
nov dec u.s u.k e.g i.e n.a s.a a.g n.v b.v sec art para vol pp ph.d m.d u.s.a s.p.a cf al""".split())
COMPANY = {"inc", "corp", "co", "ltd", "llc", "lp", "plc", "n.a", "l.p"}      # these also end sentences
STARTER = re.compile(r"(?:The|On|In|As|This|These|It|An|Under|Pursuant|For|At|Upon|Also|Each|If|Such|Our|We|Following|After|Additionally|However) ")
MAX_WORDS = 4000            # a filing's first words: a 400-page exhibit must not outweigh fifty short notices
MAX_N = 4
STOP = set("""a an and are as at be been by for from has have in into is it its of on or such that the their this to was
were will with which any all not no we our us i ii iii iv january
february march april may june july august september october november december monday tuesday wednesday thursday friday
saturday sunday""".split())
# An exchange-act cover, signature and exhibit index say nothing about what happened.
BOILER = re.compile(r"signatures?\s+pursuant to the requirements|exhibit (?:no|number|index)|forward-looking statements|"
                    r"private securities litigation reform act|shall not be deemed .{0,20}filed", re.I)


# A clause ends at punctuation, at any figure (dates and amounts split phrases, never join them), at a blank line.
BREAK = re.compile(r"[.;:!?()\[\]\"\u201c\u201d]\s|\n\s*\n|[$]?\d[\d,.%/-]*")
_APOS = str.maketrans({"\u2019": "'", "\u2018": "'"})


def sentences(text):
    """The text's sentences, uncut, in order. "Acme, Inc. (the" and "J.P. Morgan" do not end one."""
    text = HEAD.sub("\n\n", text or "")
    last = 0
    for m in END.finditer(text):
        if m.group(2) is None:                      # a full stop; a blank line always ends a sentence
            cut = text[last:m.start()].rsplit(None, 1)
            w = cut[-1].lstrip("(\"'\u201c").lower() if cut else ""
            short = w in ABBREV or len(w) == 1 and w.isalpha() or re.fullmatch(r"(?:[a-z]\.)+[a-z]", w)
            if text[m.start()] == "." and short and not (w in COMPANY and STARTER.match(text, m.end())):
                continue
        s = " ".join(text[last:m.end()].split())
        last = m.end()
        if s:
            yield s
    s = " ".join(text[last:].split())
    if s:
        yield s


def _alike(a, b):
    """The same sentence, give or take a name or a date."""
    a, b = set(WORD.findall(a.lower())), set(WORD.findall(b.lower()))
    return len(a & b) >= 0.8 * (len(a | b) or 1)


def words(text):
    return WORD.findall(HEAD.sub(" ", text or "").lower().translate(_APOS))[:MAX_WORDS]


@functools.lru_cache(maxsize=4096)
def phrases(text):
    """The set of phrases (1..MAX_N words) in a text, inside one clause, never starting or ending with a stop word."""
    out, left = set(), MAX_WORDS
    for clause in BREAK.split(HEAD.sub(" ", text or "").lower().translate(_APOS)):
        w = WORD.findall(clause)[:left]
        left -= len(w)
        for i in range(len(w)):
            if w[i] in STOP:
                continue
            for n in range(1, MAX_N + 1):
                if i + n > len(w):
                    break
                if w[i + n - 1] in STOP or (n == 1 and len(w[i]) < 4):
                    continue
                out.add(" ".join(w[i:i + n]))
        if left <= 0:
            break
    return frozenset(out)


def lookup(wanted):
    """An index of wanted phrases for `present`: {first word: the rest of each phrase that starts with it}."""
    index = {}
    for p in wanted:
        w = p.split()
        index.setdefault(w[0], []).append((tuple(w[1:]), p))
    return index


def present(text, index):
    """`phrases(text) & wanted`, without building the rest: a reference of thousands of texts is only asked about the few
    phrases that matter. Same clauses, same word budget, same result."""
    out, left = set(), MAX_WORDS
    if not index:
        return out
    for clause in BREAK.split(HEAD.sub(" ", text or "").lower().translate(_APOS)):
        w = WORD.findall(clause)[:left]
        left -= len(w)
        for i, x in enumerate(w):
            for rest, p in index.get(x, ()):
                n = len(rest)
                if n == 0 or tuple(w[i + 1:i + 1 + n]) == rest:
                    out.add(p)
        if left <= 0:
            break
    return out


@functools.lru_cache(maxsize=4096)
def _shingles(text):
    w = [x for x in words(text)[:1500] if not x.isdigit()]
    return frozenset(hash_(" ".join(w[i:i + 5])) for i in range(0, max(1, len(w) - 4)))


def hash_(s):
    """A hash that is the same in every process (Python's own is salted)."""
    import zlib
    return zlib.crc32(s.encode("utf-8"))


def collapse(texts, limit=0.9):
    """Group near-identical texts: {doc_id: text} -> list of lists of doc_ids, the earliest id first.
    Two texts are one when 90% of all their five-word runs are shared. Short notices share so much legal
    wording that a looser rule (80% of the shorter one) merged 168 separate SVB notices into 126."""
    groups = []
    for doc in sorted(texts):
        s = _shingles(texts[doc])
        for g in groups:
            if min(len(s), len(g[0])) < limit * max(len(s), len(g[0])):
                continue                    # sizes alone rule it out
            if len(s & g[0]) >= limit * (len(s | g[0]) or 1):
                g[1].append(doc)
                break
        else:
            groups.append((s, [doc]))
    return [g[1] for g in groups]


def _pairs(p):
    w = p.split()
    return set(zip(w, w[1:])) or {(w[0],)}


def _same(a, b):
    """Two phrases about one thing: they share a pair of neighbouring words, or one is a word of the other."""
    pa, pb = _pairs(a), _pairs(b)
    if len(a.split()) == 1 or len(b.split()) == 1:
        return bool(set(a.split()) & set(b.split()))
    return bool(pa & pb)


def _fold(ranked, sets):
    """Keep one wording per subject: a phrase that shares words with a kept one, in (nearly) the same filings, is
    dropped; when it is longer and as common it takes the kept one's place."""
    kept = []
    for p in ranked:
        for i, k in enumerate(kept):
            if _same(p, k) and len(sets[p] & sets[k]) >= 0.8 * min(len(sets[p]), len(sets[k])):
                if k in p and len(sets[p]) >= 0.8 * len(sets[k]):
                    kept[i] = p
                break
        else:
            kept.append(p)
    out = []
    for p in kept:                  # a replacement can now repeat another kept phrase
        if not any(_same(p, q) and len(sets[p] & sets[q]) >= 0.8 * min(len(sets[p]), len(sets[q])) for q in out):
            out.append(p)
    return out


def phrase_table(group, ordinary, top=12, min_docs=3, min_share=0.08):
    """`group`, `ordinary`: {doc_id: text}. Returns the phrases that set the group apart, best first."""
    gs = collapse(group)
    first = [g[0] for g in gs]
    os_ = [g[0] for g in collapse(ordinary)]
    fg, fo = collections.defaultdict(set), collections.Counter()
    for d in first:
        for p in phrases(group[d]):
            fg[p].add(d)
    for d in os_:
        fo.update(phrases(ordinary[d]))
    n, m = len(first), len(os_)
    rows = []
    for p, docs in fg.items():
        k = len(docs)
        if k < min_docs or k < min_share * n:
            continue
        a, b = (k + 0.5) / (n + 1), (fo[p] + 0.5) / (m + 1)
        if a <= b:
            continue
        rows.append((math.log(a / b) * math.sqrt(k), p))
    rows.sort(key=lambda r: (-r[0], r[1]))
    rows = rows[:400]
    score = {p: s for s, p in rows}
    # phrases from one repeated sentence tie exactly; then a name ("Silicon Valley Bank") beats plain words
    name = {p: any(p.title() in group[d].translate(_APOS) for d in sorted(fg[p])[:10]) for p in score}
    order = sorted(score, key=lambda p: (-round(score[p], 2), not name[p], -len(p.split()), p))
    kept = _fold(order, fg)[:top]
    return {"filings": len(group), "distinct": n, "ordinary": m,
            "phrases": [{"phrase": p, "in_group": len(fg[p]), "of_group": n, "in_ordinary": fo[p], "of_ordinary": m,
                         "score": round(score[p], 3)} for p in kept]}


TIES = {"shortest": lambda s: -len(s), "earliest": lambda s: 0, "longest": len}


def quotes(group, meta, table, limit=5, tie="shortest"):
    """Sentences that carry the top phrases, one per company, different sentences first, in time order. `meta`: {doc_id: {company, url,
    published_at}}. The sentence is the filing's own, uncut. `tie` chooses among a filing's equally good sentences."""
    rank = TIES[tie]
    want = [r["phrase"] for r in table["phrases"][:6]]
    if not want:
        return []
    out, seen = [], set()
    cand = []
    for d in group:
        m = meta.get(d) or {}
        best = None
        for s in sentences(group[d]):
            if not 50 <= len(s) <= 420 or BOILER.search(s):
                continue
            low = " ".join(WORD.findall(s.lower().translate(_APOS)))
            hits = sum(1 for p in want if p in low)
            if hits and (best is None or (hits, rank(s)) > best[:2]):
                best = (hits, rank(s), s)
        if best:
            cand.append((-best[0], str(m.get("published_at") or ""), d, best[2]))
    for again in (False, True):             # different sentences first; a repeated one only to show another company says it
        for _neg, _pub, d, s in sorted(cand):
            m = meta.get(d) or {}
            who = m.get("company") or d
            if len(out) >= limit or who in seen or any(_alike(s, q["quote"]) for q in out) and not (again and m.get("company")):
                continue
            seen.add(who)
            out.append({"doc_id": d, "company": m.get("company"), "published_at": m.get("published_at"),
                        "url": m.get("url"), "quote": s})
    out.sort(key=lambda r: (str(r["published_at"] or ""), r["doc_id"]))
    return out


# a form's own words: what the law says the item is called, or where its text is found
FORM_WORDS = re.compile(r"incorporated (?:herein |into this \S+ )?by reference|^(?:departure of directors|entry into a|termination of a|completion of|"
                        r"creation of a|results of operations|regulation fd|other events|financial statements|unregistered sales|"
                        r"material modification|changes in|amendments? to|bankruptcy or|triggering events|costs associated|"
                        r"material impairment|notice of delisting|election of directors|appointment of)", re.I)


def openings(group, meta, limit=3):
    """The first telling sentences of near-copy filings, at most `limit` of them in all: a group with no wording three
    different filings share has nothing else to show. One per distinct text first, then the next of the first one."""
    per = []
    for g in collapse(group):
        m = meta.get(g[0]) or {}
        ss = [s for s in sentences(group[g[0]]) if 60 <= len(s) <= 420 and not BOILER.search(s)
              and not FORM_WORDS.search(s) and not s.lower().startswith("item ")]
        per.append((g[0], m, ss[:limit]))
    out, i = [], 0
    while len(out) < limit and i < limit:
        for d, m, ss in per:
            if len(out) < limit and i < len(ss) and not any(_alike(ss[i], q["quote"]) for q in out):
                out.append({"doc_id": d, "company": m.get("company"), "published_at": m.get("published_at"), "url": m.get("url"), "quote": ss[i]})
        i += 1
    return out


def describe(group, ordinary, meta, top=12, n_quotes=5):
    """The whole answer for one group of filings."""
    t = phrase_table(group, ordinary, top=top)
    # the earliest of equally good sentences: rated clearer than the shortest by two blind judges (quote-choice-test.md)
    t["quotes"] = quotes(group, meta, t, limit=n_quotes, tie="earliest")
    opened = not t["quotes"]
    if opened:
        t["quotes"] = openings(group, meta)
    t["note"] = ("Words over-represented in these filings against ordinary filings of the same kind. It describes what "
                 "they say; it does not say why.")
    if t["distinct"] < t["filings"]:
        t["note"] += " %d of %d filings are near-copies of others and count once." % (t["filings"] - t["distinct"], t["filings"])
    if opened and t["quotes"]:
        t["note"] += (" No wording is shared by three different filings." if not t["phrases"] else "") + " The quotes are opening sentences."
    if t["ordinary"] < 20:
        t["note"] += " Few ordinary filings to compare with (%d): read with care." % t["ordinary"]
    return t
