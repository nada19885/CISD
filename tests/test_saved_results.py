"""
Saved results of the CR Summarizer and the BRD Gap Detector: each run is stored (result only, never the uploaded
files), listed newest first, can be opened and deleted, and with open_access off only its author (or an admin) sees it.

    python tests/test_saved_results.py
"""
import io
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "local_dev"))
STORE = tempfile.mkdtemp(prefix="cisd_cr_store_")

from run_local import create_app  # noqa: E402

app = create_app(STORE, user="analyst1")
C = app.test_client()
from cisd import tools  # noqa: E402
from cisd.config import SETTINGS  # noqa: E402
from docx import Document  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def cr_docx(text):
    buf = io.BytesIO()
    d = Document()
    d.add_paragraph(text)
    d.save(buf)
    return buf.getvalue()


def run_cr(name, user="analyst1"):
    r = C.post("/api/tools/cr", data={"cr": (io.BytesIO(cr_docx("CR: add SSO to the portal.")), name)},
               content_type="multipart/form-data", headers={"X-Local-User": user}).get_json()
    for _ in range(100):
        j = C.get(f"/api/tools/jobs/{r['job_id']}", headers={"X-Local-User": user}).get_json()
        if j["status"] != "running":
            return j
        time.sleep(0.05)
    return j


def saved(user="analyst1"):
    return C.get("/api/tools/cr/saved", headers={"X-Local-User": user}).get_json()


print("== each summary is saved")
j1 = run_cr("CR-1001.docx")
time.sleep(1.1)
j2 = run_cr("CR-1002.docx")
check(j1["status"] == "done" and j1["result"] and j1["saved"]["id"].startswith("CR"), "the job returns the summary and the saved id")
lst = saved()
check([r["file_name"] for r in lst] == ["CR-1002.docx", "CR-1001.docx"], "listed newest first")
check(all("result" not in r for r in lst), "the list carries no summary text")
rec = C.get(f"/api/tools/cr/saved/{j1['saved']['id']}").get_json()
check(rec["result"] == j1["result"] and rec["created_by"] == "analyst1", "opening returns the saved summary")
files = os.listdir(os.path.join(STORE, "cr_summaries"))
check(len(files) == 2 and all(f.endswith(".json") for f in files), "only the summaries are stored (no uploaded document)")

print("== access")
SETTINGS["open_access"] = False
try:
    check(saved("other") == [], "another user does not see them when open_access is off")
    r = C.get(f"/api/tools/cr/saved/{j1['saved']['id']}", headers={"X-Local-User": "other"})
    check(r.status_code == 400, "nor open one")
    r = C.delete(f"/api/tools/cr/saved/{j1['saved']['id']}", headers={"X-Local-User": "other"})
    check(r.status_code == 400 and len(saved()) == 2, "nor delete one")
finally:
    SETTINGS["open_access"] = True
check(len(saved("other")) == 2, "with open_access on, everyone sees them")
r = C.get("/api/tools/cr/saved/..%2F..%2Fsecret")
check(r.status_code in (400, 404), "a malformed id is refused")
check(C.get("/api/tools/cr/saved/CR../x").status_code in (400, 404), "a path-like id is refused")

print("== delete")
r = C.delete(f"/api/tools/cr/saved/{j1['saved']['id']}").get_json()
check(r == {"deleted": j1["saved"]["id"]} and [x["file_name"] for x in saved()] == ["CR-1002.docx"], "deleted")

print("== a storage failure still shows the summary")
orig = tools.get_store
tools.get_store = lambda: (_ for _ in ()).throw(RuntimeError("folder offline"))
try:
    j = run_cr("CR-1003.docx")
finally:
    tools.get_store = orig
check(j["status"] == "done" and j["result"] and "could not be saved" in j["saved"]["error"], "the summary is returned with a save error")

print("== BRD gap detector results are saved too, separately")
from openpyxl import Workbook  # noqa: E402


def xlsx():
    buf = io.BytesIO()
    wb = Workbook()
    wb.active.append(["Question", "Answer"])
    wb.active.append(["Is MFA enforced?", "Yes"])
    wb.save(buf)
    return buf.getvalue()


def run_gap(brd, q, user="analyst1"):
    r = C.post("/api/tools/gap", data={"brd": (io.BytesIO(cr_docx("BRD: login with password only.")), brd),
                                       "questionnaire": (io.BytesIO(xlsx()), q)},
               content_type="multipart/form-data", headers={"X-Local-User": user}).get_json()
    for _ in range(100):
        j = C.get(f"/api/tools/jobs/{r['job_id']}", headers={"X-Local-User": user}).get_json()
        if j["status"] != "running":
            return j
        time.sleep(0.05)
    return j


g = run_gap("BRD-Payments.docx", "ISRA-Q.xlsx")
check(g["status"] == "done" and g["result"] and g["saved"]["id"].startswith("GA"), "the gap job returns the result and the saved id")
gl = C.get("/api/tools/gap/saved").get_json()
check(len(gl) == 1 and gl[0]["file_name"] == "BRD-Payments.docx" and gl[0]["questionnaire_name"] == "ISRA-Q.xlsx",
      "listed with the BRD and questionnaire names")
check(all(r["id"].startswith("CR") for r in saved()), "the CR list does not include gap analyses")
grec = C.get(f"/api/tools/gap/saved/{g['saved']['id']}").get_json()
check(grec["result"] == g["result"], "opening returns the saved gap analysis")
check(sorted(os.listdir(os.path.join(STORE, "gap_analyses"))) == [g["saved"]["id"] + ".json"], "stored in gap_analyses/ (no uploaded file)")
check(C.get(f"/api/tools/cr/saved/{g['saved']['id']}").status_code == 400, "a gap id is not accepted as a CR id")
check(C.get("/api/tools/other/saved").status_code == 400, "an unknown tool is refused")
SETTINGS["open_access"] = False
try:
    check(C.get("/api/tools/gap/saved", headers={"X-Local-User": "other"}).get_json() == [], "another user does not see it when open_access is off")
finally:
    SETTINGS["open_access"] = True
check(C.delete(f"/api/tools/gap/saved/{g['saved']['id']}").get_json() == {"deleted": g["saved"]["id"]}
      and C.get("/api/tools/gap/saved").get_json() == [], "deleted")

print("\nALL PASSED" if not FAILS else f"\n{len(FAILS)} FAILED")
sys.exit(1 if FAILS else 0)
