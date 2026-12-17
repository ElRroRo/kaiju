"""Matching an entity we know to an org record keyed by NAME (Wave 1's hard thing).

Federal databases (USASpending, EPA ECHO, SBIR, NIH RePORTER, openFDA) know
companies by name and address, not by CIK. The rule mirrors the LEI rule
(resolve.lei_match) minus the jurisdiction leg these sources do not carry:

  name  the candidate's normalized name equals one of the entity's normalized
        names (EDGAR conformed or former, GLEIF legal or other)
  geo   a candidate address shares a 5-digit postal code with one of the
        entity's stated addresses, or both city and state

Both legs, every time. A same-name record somewhere else is NOT the entity -
USASpending holds two "APPLE INC" registrations and two "JPMORGAN CHASE & CO."
(measured 2026-09-23) - and it becomes a mention, never a match.

Name-prefix relatives ("NVIDIA PUBLIC SECTOR CORPORATION" beside "NVIDIA
CORP") are #7's ring-2 material: inferred, terminal, visible as mentions,
never counted. Whether a prefix is distinctive enough to mean anything is a
heuristic, stated as one: the entity's core must be two or more tokens, or
one token of six or more characters. "APPLE" is not distinctive; "NVIDIA" is.

Pure ASCII by project convention.
"""

from . import names

# Only true legal-form tokens are stripped. "GROUP", "HOLDINGS" and "COMPANY" are
# part of what makes a name distinctive: stripping them turned "THE PORTLAND GROUP
# INCORPORATED" into the core "PORTLAND", which matched every facility in every
# Portland (measured 2026-09-23). CO is already COMPANY's folded form in names.norm.
LEGAL_FORMS = {"CORP", "INC", "CO", "LTD", "LLC", "PLC", "LP", "LLP", "SA", "NV", "AG",
               "GMBH", "BV", "AND", "THE"}


def squash(normed):
    """A normalized name with each run of single letters joined: "J M SMUCKER
    CO" and "JM SMUCKER CO" (openFDA's "The JM Smucker Company LLC") are one
    name. Only for COMPARING and SEARCHING - names.norm itself is unchanged,
    because Exhibit 21's finding identity is built from it (measured
    2026-09-23: the J.M. Smucker recalls never matched the SEC's "J M SMUCKER
    Co")."""
    out, run = [], []
    for t in normed.split():
        if len(t) == 1 and t.isalpha():
            run.append(t)
            continue
        if run:
            out.append("".join(run))
            run = []
        out.append(t)
    if run:
        out.append("".join(run))
    return " ".join(out)


def fold(normed):
    """A normalized name with a trailing article dropped: SAM indexes a name
    with its article last, so "HILLSHIRE BRANDS COMPANY, THE" is The Hillshire
    Brands Company (whose leading THE names.norm already drops). It never merged
    with Tyson's Exhibit 21 line (measured 2026-09-24). For COMPARING only, like
    squash: names.norm keys findings and stays as it is."""
    toks = normed.split()
    if len(toks) > 1 and toks[-1] == "THE":
        toks.pop()
    return " ".join(toks)


def _norm(name):
    return squash(fold(names.norm(name)))


def lead(name):
    """The first word of a name's comparison form, or None: every name the
    site-name leg accepts for an entity shares it with one of the entity's
    names, so a bulk file indexed by it is read a word at a time (openFDA)."""
    toks = _norm(name or "").split()
    return toks[0] if toks else None


def core(name):
    """The distinctive part of a name: normalized, trailing legal forms removed."""
    toks = _norm(name).split()
    while toks and toks[-1] in LEGAL_FORMS:
        toks.pop()
    return " ".join(toks)


def distinctive(core_name):
    toks = core_name.split()
    return len(toks) >= 2 or (len(toks) == 1 and len(toks[0]) >= 6)


def name_leg(entity_names, candidate_name):
    want = {}
    for n in entity_names:
        want.setdefault(_norm(n), n)
    c = _norm(candidate_name)
    if c and c in want:
        return {"entity": want[c], "candidate": candidate_name, "normalized": c}
    return None


def geo_leg(entity_addresses, candidate_addresses):
    for ca in candidate_addresses:
        for ea in entity_addresses:
            cz, ez = names.zip5(ca.get("zip")), names.zip5(ea.get("zip"))
            if cz and ez and cz == ez:
                return {"postal_code": cz, "entity": ea.get("kind"), "candidate": ca.get("kind")}
            cc, ec = names.norm_city(ca.get("city")), names.norm_city(ea.get("city"))
            cs, es = (ca.get("state") or "").upper(), (ea.get("state") or "").upper()
            if cc and cc == ec and cs and cs == es:
                return {"city": cc, "state": cs, "entity": ea.get("kind"),
                        "candidate": ca.get("kind")}
    return None


def site_name_leg(entity_names, site_name):
    """The name leg for sources that name a SITE or a firm as it styles itself
    (EPA facilities, FDA recalling firms): the entity's full name, or its
    distinctive core, or a name that begins with that core ("CHURCHILL DOWNS -
    WEST SIDE IMPROVEMENTS"). Never enough alone - always paired with geo_leg."""
    fn = _norm(site_name)
    if not fn:
        return None
    for n in entity_names:
        full, k = _norm(n), core(n)
        if fn == full:
            return {"candidate": site_name, "entity": n, "rule": "full_name"}
        if k and distinctive(k) and (fn == k or fn.startswith(k + " ")):
            return {"candidate": site_name, "entity": n, "rule": "distinctive_core", "core": k}
    return None


def name_grade(entity_names, site_name):
    """How closely a site or firm name names this entity, comparable across the
    subject's entities (#21): (3, n) it IS the full legal name, (2, n) it begins
    with the full legal name, (1, n) it is or begins with a distinctive core of n
    tokens. None exactly when site_name_leg refuses it, so an entity is only ever
    out-named by a rival whose own fetch would accept the record. A longer name
    is a closer one: "CHEMOURS CO FC LLC - FAYETTEVILLE WORKS" names The Chemours
    Company FC, LLC before it names Chemours Co."""
    fn = _norm(site_name)
    if not fn:
        return None
    best = None
    for n in entity_names:
        full, k = _norm(n), core(n)
        if not full:
            continue
        ok_core = bool(k) and distinctive(k)
        if fn == full:
            g = (3, len(full.split()))
        elif ok_core and fn.startswith(full + " "):
            g = (2, len(full.split()))
        elif ok_core and (fn == k or fn.startswith(k + " ")):
            g = (1, len(k.split()))
        else:
            continue
        if best is None or g > best:
            best = g
    return best


PARENT_HQ_RULE = "exact legal name at the parent's headquarters"


def entity_geo(entity, site_name, loc, grade=None):
    """The geo leg for one record against one entity: its own stated addresses,
    or - for an entity with none - its parent's headquarters, but ONLY when the
    record carries the entity's exact full legal name (the owner's rule for #20,
    2026-09-24: Baxter Healthcare Corporation files 415 of its 434 recalls from
    Baxter's Deerfield headquarters). A borrowed address says so in the leg."""
    own = entity.addresses()
    if own:
        return geo_leg(own, [loc])
    inherited = getattr(entity, "parent_hq", None) or []
    if not inherited:
        return None
    g = grade if grade is not None else name_grade(entity.names, site_name)
    if not g or g[0] != 3:
        return None
    leg = geo_leg(inherited, [loc])
    return dict(leg, inherited="parent_hq", rule=PARENT_HQ_RULE) if leg else None


def owners(entities, site_name, loc):
    """The node ids, among `entities` (EntityViews), that pass BOTH legs for a
    record at the best name grade. One record, one legal person: the recall
    Abbott Laboratories filed is Abbott's, not Abbott Laboratories Limited's
    (Hong Kong) nor Abbott Laboratories Inc.'s, though all three carry the core
    (measured 2026-09-24: 229 copies on ABT)."""
    best, won = None, []
    for e in entities:
        g = name_grade(e.names, site_name)
        if g is None or not entity_geo(e, site_name, loc, g):
            continue
        if best is None or g > best:
            best, won = g, [e.node_id]
        elif g == best:
            won.append(e.node_id)
    return sorted(won)


def claim(entity, siblings, site_name, loc, eligible=None):
    """Whose record is it, for a record `entity` already passes both legs for.

    Returns (verdict, winners): 'own' when this entity alone names it best,
    'sibling' when another of the subject's entities names it better (that
    entity's own fetch records it), 'tie' when several name it equally well -
    then it is a mention, visible and never counted (#7). `eligible` limits the
    rivals to entities the same collector sweeps."""
    pool = [s for s in siblings or () if eligible is None or eligible(s)]
    if entity.node_id not in {s.node_id for s in pool}:
        pool.append(entity)
    won = owners(pool, site_name, loc)
    if not won or won == [entity.node_id]:
        return "own", won or [entity.node_id]
    if entity.node_id in won:
        return "tie", won
    return "sibling", won


def search_terms(entity_names, limit=3):
    """What to search a name-keyed source for: each full name, and each core that
    is distinctive enough to search on its own."""
    out = []
    for n in entity_names[:limit]:
        k = core(n)
        # The squashed forms, and the spaced form where it differs: a source
        # that indexes "J M SMUCKER" as three tokens needs the spaced phrase.
        for q in (k, _norm(n), names.norm(n)):
            if q and q not in out and (q != k or distinctive(q)):
                out.append(q)
    return out


def affiliate(entity_names, candidate_name):
    """A candidate whose name starts with the entity's distinctive core, but is
    not the entity's name: a possible affiliate (ring-2, mention only)."""
    c = _norm(candidate_name)
    for n in entity_names:
        k = core(n)
        if k and distinctive(k) and (c == k or c.startswith(k + " ")) \
                and not name_leg(entity_names, candidate_name):
            return k
    return None
