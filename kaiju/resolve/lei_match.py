"""CIK -> LEI, by a deterministic three-leg rule (the correction posted on #10).

EDGAR's submissions record has an `lei` field, and it is null for NVIDIA,
Apple and JPMorgan alike (measured 2026-09-23). When it IS populated it wins -
a shared identifier is the strongest leg there is. Otherwise GLEIF supplies
candidates and a candidate is accepted only if ALL of:

  name          its normalized legal name (or a GLEIF other name) equals the
                normalized EDGAR name or one of EDGAR's former names
  jurisdiction  GLEIF's jurisdiction is "US-" + EDGAR's state of incorporation
  geo           a GLEIF legal or HQ address shares a 5-digit postal code with an
                EDGAR address, or shares both city and state with one

and exactly ONE candidate passes. None, or more than one, resolves nothing and
the caller records an unresolved mention listing the candidates. Never guessed.

When EDGAR states no state of incorporation at all, the jurisdiction leg is
UNAVAILABLE rather than failed: the match then rests on name and geo, still
requires a single passing candidate, and the evidence says the leg was
unavailable. A stated state that disagrees with GLEIF always rejects.

v2 (2026-10-08), two failures measured on AMD and TSMC:

  * A foreign issuer's EDGAR address has a country and no US state (TSMC:
    Hsinchu, Taiwan, no postal code), so the city-and-state geo test could
    never hold. For an EDGAR address with no state, the same city in the same
    COUNTRY is the geo leg.
  * GLEIF holds only the registered agent's address for some issuers (AMD:
    Wilmington, DE for both legal and HQ), so no geo test can ever hold. The
    geo leg may then be met by WIKIDATA instead: the one Wikidata item that
    states the subject's CIK also states this LEI. Wikidata corroborates and
    never decides (#10): it can only stand in for geo, the GLEIF record must
    still pass name and jurisdiction against EDGAR, and exactly one candidate
    must pass. A wrong LEI on Wikidata fails the name leg.

The legs are returned as an evidence set (#7): which legs held, on what values,
so a leg later found wrong can be traced to every resolution that rested on it.
This module is pure - no I/O - so it is tested on recorded real responses.

Pure ASCII by project convention.
"""

from . import jurisdictions, names

RULE = "gleif_match_v2"
UNAVAILABLE = "unavailable: EDGAR states no state of incorporation"


def edgar_facts(submissions):
    """The parts of an EDGAR submissions record the rule reads."""
    nm = [submissions.get("name") or ""]
    for f in submissions.get("formerNames") or []:
        if f.get("name"):
            nm.append(f["name"])
    addrs = []
    # Business before mailing, so evidence cites the operating address when both hold.
    by_kind = submissions.get("addresses") or {}
    for kind in sorted(by_kind, key=lambda k: (k != "business", k)):
        a = by_kind[kind]
        if not a:
            continue
        foreign = a.get("isForeignLocation") == 1
        addrs.append({"kind": kind, "city": a.get("city"),
                      "state": None if foreign else a.get("stateOrCountry"),
                      "zip": a.get("zipCode"),
                      "country": jurisdictions.country(a.get("country")) if foreign else "US"})
    return {
        "names": [n for n in nm if n],
        "state_of_incorporation": (submissions.get("stateOfIncorporation") or "").strip().upper(),
        "addresses": addrs,
        "lei": (submissions.get("lei") or "").strip() or None,
    }


def _gleif_names(rec):
    e = rec["attributes"]["entity"]
    out = [e["legalName"]["name"]]
    for key in ("otherNames", "transliteratedOtherNames"):
        for o in e.get(key) or []:
            if o.get("name"):
                out.append(o["name"])
    return out


def _gleif_addresses(rec):
    e = rec["attributes"]["entity"]
    out = []
    for kind in ("legalAddress", "headquartersAddress"):
        a = e.get(kind) or {}
        region = (a.get("region") or "")
        out.append({"kind": kind, "city": a.get("city"), "zip": a.get("postalCode"),
                    "state": region[3:] if region.startswith("US-") else None,
                    "country": (a.get("country") or "").upper() or None})
    return out


def legs(edgar, rec, corroborations=None):
    """Evaluate the three legs for one GLEIF candidate. Returns a dict whose
    values are the matched evidence (truthy) or None (the leg failed).

    `corroborations` maps an LEI to the Wikidata item found by the subject's
    CIK that states it; the "wikidata" entry holds that item when it names
    this candidate. It can stand in for geo, never for name or jurisdiction."""
    e = rec["attributes"]["entity"]

    # First spelling wins, and edgar["names"] lists the current name first, so the
    # evidence cites the current name when a former one normalizes the same.
    edgar_norms = {}
    for n in edgar["names"]:
        edgar_norms.setdefault(names.norm(n), n)
    name_leg = None
    for g in _gleif_names(rec):
        n = names.norm(g)
        if n and n in edgar_norms:
            name_leg = {"gleif": g, "edgar": edgar_norms[n], "normalized": n}
            break

    # Three states, not two. EDGAR states no state of incorporation for some
    # issuers (Monster Beverage, measured 2026-09-23): that leg is then
    # UNAVAILABLE, which is not the same as contradicted. evaluate() accepts an
    # unavailable leg only when the other two hold and one candidate is left;
    # a contradicted one always rejects.
    jur_leg = None
    soi = edgar["state_of_incorporation"]
    if soi and e.get("jurisdiction") == "US-" + soi:
        jur_leg = e["jurisdiction"]
    elif not soi:
        jur_leg = UNAVAILABLE

    geo_leg = None
    for ga in _gleif_addresses(rec):
        for ea in edgar["addresses"]:
            gz, ez = names.zip5(ga["zip"]), names.zip5(ea["zip"])
            if gz and ez and gz == ez:
                geo_leg = {"postal_code": gz, "gleif": ga["kind"], "edgar": ea["kind"]}
                break
            gc, ec = names.norm_city(ga["city"]), names.norm_city(ea["city"])
            if gc and gc == ec and ga["state"] and ga["state"] == (ea["state"] or "").upper():
                geo_leg = {"city": gc, "state": ga["state"], "gleif": ga["kind"],
                           "edgar": ea["kind"]}
                break
            # A foreign EDGAR address states a country, never a state (v2).
            if (gc and gc == ec and not ea["state"] and ea.get("country")
                    and ea["country"] != "US" and ga.get("country") == ea["country"]):
                geo_leg = {"city": gc, "country": ga["country"], "gleif": ga["kind"],
                           "edgar": ea["kind"]}
                break
        if geo_leg:
            break

    wd = (corroborations or {}).get(rec.get("id"))
    wd_leg = {"qid": wd, "rule": "the Wikidata item found by the subject's CIK states this LEI"} \
        if wd else None
    return {"name": name_leg, "jurisdiction": jur_leg, "geo": geo_leg, "wikidata": wd_leg}


def _passes(lg):
    return bool(lg["name"] and lg["jurisdiction"] and (lg["geo"] or lg["wikidata"]))


def evaluate(edgar, candidates, corroborations=None):
    """Apply the rule. `candidates` is a list of GLEIF lei-record `data` items;
    `corroborations` is {lei: qid} from Wikidata (see legs()).

    Returns {"status": "matched"|"none"|"ambiguous", "lei", "evidence",
    "candidates": [...]} where `candidates` summarises every one considered."""
    if edgar.get("lei"):
        return {"status": "matched", "lei": edgar["lei"], "decision": "source",
                "evidence": {"rule": "edgar_lei_field", "legs": {"unique_id": edgar["lei"]}},
                "candidates": []}

    seen, summary, passing = set(), [], []
    for rec in candidates:
        lei = rec.get("id")
        if not lei or lei in seen:
            continue
        seen.add(lei)
        lg = legs(edgar, rec, corroborations)
        ok = _passes(lg)
        ent = rec["attributes"]["entity"]
        # "wikidata" is never reported missing: it only stands in for geo.
        missing = [k for k in ("name", "jurisdiction") if not lg[k]]
        if not (lg["geo"] or lg["wikidata"]):
            missing.append("geo")
        summary.append({"lei": lei, "legal_name": ent["legalName"]["name"],
                        "jurisdiction": ent.get("jurisdiction"),
                        "legs_met": sorted(k for k, v in lg.items() if v and v != UNAVAILABLE),
                        "legs_unavailable": sorted(k for k, v in lg.items() if v == UNAVAILABLE),
                        "legs_missing": sorted(missing)})
        if ok:
            passing.append((lei, lg))

    if len(passing) == 1:
        lei, lg = passing[0]
        return {"status": "matched", "lei": lei, "decision": "rule",
                "evidence": {"rule": RULE, "legs": lg, "candidates_considered": len(summary)},
                "candidates": summary}
    return {"status": "ambiguous" if passing else "none", "lei": None, "decision": None,
            "evidence": {"rule": RULE, "passing": [p[0] for p in passing],
                         "candidates_considered": len(summary)},
            "candidates": summary}
