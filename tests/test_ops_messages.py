"""
Operational messages: what an administrator sees in the UI and in the webapp backend log.

    python tests/test_ops_messages.py

Covers: a missing managed folder gives an actionable message (not "Internal error"), every job writes its start and
its outcome (with the reason when it fails) to the backend log, and extraction on image-only documents that OCR could
not read explains why instead of saying "upload documents first".
"""
import io
import logging
import os
import sys
import tempfile
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "local_dev"))
STORE = tempfile.mkdtemp(prefix="cisd_ops_store_")

from run_local import create_app  # noqa: E402

app = create_app(STORE, user="analyst1")
C = app.test_client()
from cisd import llm, storage  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


class Capture(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


cap = Capture()
logging.getLogger("cisd").addHandler(cap)
logging.getLogger("cisd").setLevel(logging.INFO)


def run_job(aid, stage):
    j = C.post(f"/api/assessments/{aid}/jobs", json={"stage": stage, "params": {}}).get_json()
    for _ in range(400):
        j = C.get(f"/api/jobs/{j['job_id']}").get_json()
        if j["status"] != "running":
            return j
        time.sleep(0.05)
    return j


# ---------------------------------------------------------------------------
print("== missing managed folder")
real_store = storage.get_store()


class MissingFolder:
    def __init__(self, ref):
        pass

    def list_paths_in_partition(self):
        raise Exception("None: b'Managed folder name not found: cisd_workbench in CISD_3'")

    def get_path_details(self, path):
        raise Exception("None: b'Managed folder name not found: cisd_workbench in CISD_3'")


fake = types.ModuleType("dataiku")
fake.Folder = MissingFolder
fake.default_project_key = lambda: "CISD_3"
sys.modules["dataiku"] = fake
storage.set_store(storage.DataikuFolderStore("cisd_workbench"))
r = C.get("/api/assessments")
msg = (r.get_json() or {}).get("error", "")
check(r.status_code == 503, f"HTTP 503, not 500 ({r.status_code})")
check("does not exist in Dataiku project CISD_3" in msg and "Create a managed folder named 'cisd_workbench'" in msg,
      "the UI gets an actionable message: " + msg[:110] + "…")
check(any("Storage:" in x for x in cap.lines), "the reason is in the backend log")
del sys.modules["dataiku"]
storage.set_store(real_store)

# ---------------------------------------------------------------------------
print("== job outcomes are written to the backend log")
aid = C.post("/api/assessments", json={"type": "isra", "name": "Ops"}).get_json()["state"]["assessment_id"]
cap.lines.clear()
j = run_job(aid, "extract")
check(j["status"] == "failed" and "No documents" in j["error"], "extraction without documents fails with a clear reason")
check(any("started: assessment" in x and "'extract'" in x for x in cap.lines), "job start is logged")
check(any("FAILED" in x and "No documents" in x for x in cap.lines), "job failure and its reason are logged")
cap.lines.clear()
j = run_job(aid, "ocr")
check(j["status"] == "done", "OCR with nothing to read finishes")
check(any("step 'ocr' done in" in x for x in cap.lines), "each step's duration is logged")
check(any(x.startswith("OCR: 0 scanned page(s) and 0 image(s) read") for x in cap.lines), "OCR counts are logged (no text)")
check(any("finished: stage 'ocr'" in x for x in cap.lines), "job success is logged")

# ---------------------------------------------------------------------------
print("== image-only documents that OCR could not read")
llm.set_vision_backend(lambda system, text, image, mime: "NO_TEXT")
from PIL import Image  # noqa: E402

buf = io.BytesIO()
Image.new("RGB", (400, 300), (250, 250, 250)).save(buf, format="PNG")
C.post(f"/api/assessments/{aid}/documents", data={"files": [(io.BytesIO(buf.getvalue()), "diagram.png")],
                                                  "roles": ["network_diagram"]}, content_type="multipart/form-data")
j = run_job(aid, "full")
check(j["status"] == "failed" and "Nothing readable yet" in j["error"], "the job explains that only images were uploaded and OCR read nothing")
st = C.get(f"/api/assessments/{aid}").get_json()["state"]
check(st["documents"][0]["parse_status"] == "no_text_found", "the document shows 'no text found'")

print("\nALL PASSED" if not FAILS else f"\n{len(FAILS)} FAILED")
sys.exit(1 if FAILS else 0)
