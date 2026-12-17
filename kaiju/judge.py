"""The owner's two judgements that the plan's gates ask for, and nothing else.

- `lines`: 40 sampled lines of answers; each is acceptable or not (Phase 2: at least 38).
- `pairs`: 20 burst stories shown twice, with and without the trained model's reading, sides shuffled (Phase 3: the
  version with the model is preferred in at least 14). A pair whose sides are the same is not shown and counts as
  "no difference".
The items are written once by tools/make_judge.py to <data>/judge/{lines,pairs}.json. Votes are appended to
<data>/judge/votes.jsonl; a later vote on the same item replaces the earlier one when counting, and nothing is erased.
Which side of a pair is which is never sent to the page. Pure ASCII by project convention.
"""
import datetime as _dt
import json
import os

from . import textstore

VOTES = {"lines": ("acceptable", "not_acceptable", "cannot_tell"), "pairs": ("left", "right", "same")}


def root():
    return os.path.join(os.path.dirname(textstore.root()), "judge")


def items(kind):
    if kind not in VOTES:
        raise ValueError("judge what? %s or %s" % tuple(VOTES))
    try:
        with open(os.path.join(root(), kind + ".json"), encoding="utf-8") as f:
            return json.load(f)
    except OSError:
        return []


def votes(kind):
    """{item id: newest vote}."""
    out = {it["id"]: {"vote": "same"} for it in items(kind) if it.get("identical")}
    try:
        with open(os.path.join(root(), "votes.jsonl"), encoding="utf-8") as f:
            for line in f:
                v = json.loads(line)
                if v["kind"] == kind:
                    out[v["id"]] = v
    except OSError:
        pass
    return out


def vote(kind, item_id, choice, note=""):
    if choice not in VOTES.get(kind, ()):
        raise ValueError("a vote on %s is one of %s" % (kind, ", ".join(VOTES.get(kind, ()))))
    if item_id not in {x["id"] for x in items(kind)}:
        raise ValueError("no such item: %s" % item_id)
    v = {"kind": kind, "id": item_id, "vote": choice, "note": (note or "")[:500],
         "at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")}
    os.makedirs(root(), exist_ok=True)
    with open(os.path.join(root(), "votes.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(v) + "\n")
    return v


def page(kind):
    """What the page may see: never which side of a pair holds the model's reading."""
    vs = votes(kind)
    out = [{k: x for k, x in it.items() if k not in ("with_model", "identical", "part")} for it in items(kind) if not it.get("identical")]
    for it in out:
        it["vote"] = (vs.get(it["id"]) or {}).get("vote")
    return {"kind": kind, "items": out, "done": sum(it["vote"] is not None for it in out)}


def result(kind):
    """The count against the plan's gate, only once every item has a vote."""
    its, vs = items(kind), votes(kind)
    left = len([x for x in its if x["id"] not in vs])
    if not its or left:
        return {"kind": kind, "items": len(its), "left": left, "gate": None}
    if kind == "lines":
        ok = sum(vs[x["id"]]["vote"] == "acceptable" for x in its)
        parts = {}
        for x in its:
            n = parts.setdefault(x.get("part") or "all", [0, 0])
            n[0] += vs[x["id"]]["vote"] == "acceptable"
            n[1] += 1
        return {"kind": kind, "items": len(its), "left": 0, "acceptable": ok, "needed": 38, "parts": parts, "gate": ok >= 38 and len(its) >= 40}
    pref = sum(vs[x["id"]]["vote"] == x["with_model"] for x in its)
    return {"kind": kind, "items": len(its), "left": 0, "with_model_preferred": pref, "same": sum(vs[x["id"]]["vote"] == "same" for x in its),
            "needed": 14, "gate": pref >= 14 and len(its) >= 20}
