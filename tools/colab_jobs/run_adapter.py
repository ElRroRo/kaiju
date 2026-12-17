"""Colab CPU job: run one Kaiju adapter on the VM and dump its series.

Reads /content/job.json {"source": id, "backfill": bool, "key_env": name or null}
and, when key_env is set, the key from /content/key.txt (exported as that
environment variable, which Context.key reads). Writes /content/series.jsonl
with kaiju.colab_series.dump and prints its own telemetry. The local machine replays the
file with kaiju.colab_series.replay.
"""
import json, os, subprocess, sys, time

subprocess.run(["tar", "xzf", "/content/kaiju.tgz", "-C", "/content"], check=True)
sys.path.insert(0, "/content")
job = json.load(open("/content/job.json"))
os.environ["KAIJU_DATA"] = "/content/kdata"
os.environ["KAIJU_SETTINGS"] = "/content/no-settings.json"
if job.get("key_env"):
    os.environ[job["key_env"]] = open("/content/key.txt").read().strip()
from kaiju import adapters, colab_series  # noqa: E402

adapters.load_all()
ctx = adapters.Context(con=None, backfill=bool(job.get("backfill")))
t0 = time.time()
try:
    n, obs = colab_series.dump(adapters.ADAPTERS[job["source"]](ctx), "/content/series.jsonl")
    print("RESULT", json.dumps({"source": job["source"], "series": n, "observations": obs,
                                "notes": ctx.notes[:10], "seconds": round(time.time() - t0, 1)}))
except Exception as e:
    print("FAILED", type(e).__name__, str(e)[:500])
    raise
