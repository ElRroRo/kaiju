"""Colab CPU job: run every Colab-routed Kaiju adapter on the VM, each on its own.

Reads /content/job.json {"sources": [{"source": id, "backfill": bool, "key_env": name or null}]}
and, for sources that need a key, /content/keys.json {ENV_NAME: value}. The keys file is deleted
as soon as it has been read, and no key is ever printed. Each adapter is run on its own: one
failing never loses the others. Writes /content/out/<source>.jsonl (kaiju.colab_series.dump),
packs them into /content/out.tgz and prints one line per source:

    RESULT {"source", "series", "observations", "notes", "seconds"}
    FAILED {"source", "error"}

The local machine (kaiju/remote.py) downloads out.tgz and replays each file into the store.
"""
import json, os, subprocess, sys, time

subprocess.run(["tar", "xzf", "/content/kaiju.tgz", "-C", "/content"], check=True)
sys.path.insert(0, "/content")
job = json.load(open("/content/job.json"))
keys = {}
if os.path.exists("/content/keys.json"):
    keys = json.load(open("/content/keys.json"))
    os.remove("/content/keys.json")
os.environ["KAIJU_DATA"] = "/content/kdata"
os.environ["KAIJU_SETTINGS"] = "/content/no-settings.json"
os.makedirs("/content/out", exist_ok=True)
from kaiju import adapters, colab_series  # noqa: E402

adapters.load_all()


def scrub(text):
    for v in keys.values():
        if v:
            text = text.replace(v, "***")
    return text


for item in job["sources"]:
    sid = item["source"]
    t0 = time.time()
    # the key reaches the adapter the way Context.key reads it: the KAIJU_<NAME> variable
    if item.get("key_env"):
        os.environ[item["key_env"]] = keys.get(item["key_env"], "")
    ctx = adapters.Context(con=None, backfill=bool(item.get("backfill")))
    try:
        n, obs = colab_series.dump(adapters.ADAPTERS[sid](ctx), "/content/out/%s.jsonl" % sid)
        print("RESULT", json.dumps({"source": sid, "series": n, "observations": obs,
                                    "notes": [list(x) for x in ctx.notes[:10]],
                                    "seconds": round(time.time() - t0, 1)}))
    except Exception as e:      # noqa: BLE001 - one source failing must not lose the others
        print("FAILED", json.dumps({"source": sid, "error": scrub("%s: %s" % (type(e).__name__, e))[:500]}))
    sys.stdout.flush()

subprocess.run(["tar", "czf", "/content/out.tgz", "-C", "/content/out", "."], check=True)
print("PACKED", os.path.getsize("/content/out.tgz"))
