"""The readers as a new install gets them: Setup's own install (a venv with PyTorch and Laya, both models from Hugging
Face), then one real question to each reader. Run by the clean-install workflow's readers job."""
import json
import os
import sys
import time

from kaiju import laya8k, readers, readers_setup, settings, setup, smallgroup

print("hardware", json.dumps(readers_setup.hardware()), "| mode", readers.mode(), flush=True)
t0 = time.time()
r = setup._install_readers()
print("install", json.dumps(r), "in %d s" % (time.time() - t0), flush=True)
if r["state"] != "done":
    log = os.path.join(settings.data_dir(), "logs", "readers-setup.log")
    print(open(log, encoding="utf-8", errors="replace").read()[-4000:] if os.path.isfile(log) else "no log at " + log)
    sys.exit(1)
print("python", readers.local_python(), "| models", readers.models_present(), flush=True)
t0 = time.time()
got, cp = readers.decide_noul(laya8k.READER, [
    ("breach", {"text": "On March 10, 2026 the Company determined that an unauthorized third party had accessed its "
                        "systems and exfiltrated customer data. The Company has notified law enforcement."}),
    ("meeting", {"text": "The annual meeting of stockholders of the Company will be held on May 5, 2026 at "
                         "10:00 a.m. Eastern Time."})], laya8k.QUESTION, laya8k.QNAME)
print("8-K reader", cp, {k: round(v, 3) for k, v in got.items()}, "in %d s" % (time.time() - t0), flush=True)
story = {"labels": ["Acme Corp", "Beta Inc", "Gamma Co"], "phrases": ["port strike", "West Coast ports"],
         "quotes": [{"company": c, "quote": "A strike at West Coast ports has halted our inbound shipments since Monday."}
                    for c in ("Acme Corp", "Beta Inc", "Gamma Co")]}
print("small-group reader", round(smallgroup.ask([story])[0], 3), flush=True)
st = readers.status()
print("status", json.dumps({k: st.get(k) for k in ("state", "backend", "device", "last_error")}), flush=True)
readers.shutdown()
if not got["breach"] > got["meeting"]:
    sys.exit("the 8-K reader ranked a meeting notice above a data breach")
