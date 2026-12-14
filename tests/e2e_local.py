"""
End-to-end test of the webapp backend with the mock LLM and a temporary local store.

    python tests/e2e_local.py [out_dir]

Covers: multi-file upload, ISRA full pipeline + review + draft/reviewed export, PT pipeline with
questionnaire-vs-tester separation, empty-questionnaire behaviour (no findings), access control,
CR summariser and BRD gap jobs.
"""
import io
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "local_dev"))
OUT = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="cisd_e2e_out_")
STORE = tempfile.mkdtemp(prefix="cisd_e2e_store_")
os.makedirs(OUT, exist_ok=True)

from run_local import create_app  # noqa: E402
import make_samples  # noqa: E402

for _t in ("TEMPLATE_ISRA.docx", "TEMPLATE_PT.docx"):
    if not os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "local_dev", _t)):
        sys.exit(f"local_dev/{_t} is missing: the approved bank templates are not stored in the repository - copy them "
                 "into local_dev/ to run this test.")


app = create_app(STORE, user="analyst1")
C = app.test_client()
SAMPLES = make_samples.make(os.path.join(OUT, "samples"))
EMPTY_XLSX = os.environ.get("CISD_EMPTY_QUESTIONNAIRE")  # optional: a real blank questionnaire
FAILS = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def api(method, path, json=None, user=None, data=None, expect=200):
    h = {"X-Local-User": user} if user else {}
    r = C.open(path, method=method, json=json, data=data, headers=h,
               content_type=None if json is not None or data is None else "multipart/form-data")
    if r.status_code != expect:
        raise AssertionError(f"{method} {path} -> {r.status_code} {r.get_data(as_text=True)[:400]}")
    return r.get_json() if r.is_json else r.data


def upload(aid, items):
    data = {"files": [], "roles": []}
    for path, role in items:
        with open(path, "rb") as fh:
            data["files"].append((io.BytesIO(fh.read()), os.path.basename(path)))
        data["roles"].append(role)
    return api("POST", f"/api/assessments/{aid}/documents", data=data)


def run_job(aid, stage, **params):
    j = api("POST", f"/api/assessments/{aid}/jobs", json={"stage": stage, "params": params})
    for _ in range(600):
        j = api("GET", f"/api/jobs/{j['job_id']}")
        if j["status"] != "running":
            break
        time.sleep(0.05)
    if j["status"] != "done":
        raise AssertionError(f"job {stage} {j['status']}: {j.get('error')}\n{j.get('trace')}")
    return api("GET", f"/api/assessments/{aid}")["state"]


def tool_job(path, data):
    j = api("POST", path, data=data)
    for _ in range(200):
        r = api("GET", f"/api/tools/jobs/{j['job_id']}")
        if r["status"] != "running":
            return r
        time.sleep(0.05)
    raise AssertionError("tool job timeout")


def save_report(aid, rec, name):
    data = api("GET", f"/api/assessments/{aid}/reports/{rec['report_id']}")
    p = os.path.join(OUT, name)
    with open(p, "wb") as fh:
        fh.write(data)
    return p


# ---------------------------------------------------------------------------------------------
print("== ISRA: two questionnaires, full pipeline")
st = api("POST", "/api/assessments", json={"type": "isra", "name": "Digital Payment Portal ISRA", "members": ["reviewer1"]})["state"]
aid = st["assessment_id"]
r = upload(aid, [(SAMPLES["isra_business_questionnaire.docx"], "business_questionnaire"),
                 (SAMPLES["isra_technical_questionnaire.docx"], "technical_questionnaire")])
check(all(x["ok"] for x in r["results"]) and len(r["state"]["documents"]) == 2, "both questionnaires uploaded in one request")
dup = upload(aid, [(SAMPLES["isra_business_questionnaire.docx"], "business_questionnaire")])
check(not dup["results"][0]["ok"], "duplicate upload rejected per file")
from cisd.config import SETTINGS  # noqa: E402
check(SETTINGS["open_access"] is True, "test phase: open access is on by default")
api("GET", f"/api/assessments/{aid}", user="outsider")
check(True, "open access: any signed-in user can open the assessment")
SETTINGS["open_access"] = False  # production behaviour
api("GET", f"/api/assessments/{aid}", user="outsider", expect=403)
check(True, "production mode: non-member gets 403")
api("GET", f"/api/assessments/{aid}", user="reviewer1")
check(True, "production mode: member can open the assessment")
SETTINGS["open_access"] = True

st = run_job(aid, "full")
check(len(st["facts"]) > 40, f"facts extracted from both documents ({len(st['facts'])})")
roles = {r for f in st["facts"] for r in f["roles"]}
check({"business_questionnaire", "technical_questionnaire"} <= roles, "facts cite both document roles")
val = st["valuation"]
check(val.get("criticality") == "Crown Jewel" and val.get("criticality_status") == "final",
      f"criticality computed by rules: {val.get('criticality')} ({val.get('criticality_status')})")
nc = sorted(c for c, x in st["controls"].items() if x["validation"] == "Non-Compliant")
print("     Non-Compliant:", nc)
covered = {q for f in st["findings"] for q in f.get("related_questions", [])}
check(set(nc) <= covered | set(st.get("uncovered_controls", [])), "every Non-Compliant control has a finding or is listed uncovered")
check(all(f["review_status"] == "pending_review" for f in st["findings"]), "AI findings start as pending review")
sev = {f["finding_id"]: (f.get("severity") or {}).get("label") if isinstance(f.get("severity"), dict) else f.get("severity") for f in st["findings"]}
print("     findings:", [(f["finding_id"], f["title"][:45], sev[f["finding_id"]]) for f in st["findings"]])

g = api("GET", f"/api/assessments/{aid}/gates")
check(any(i["level"] == "block" for i in g), "gates block reviewed export before analyst review")
rep = api("POST", f"/api/assessments/{aid}/export", json={"mode": "reviewed"})
check(rep["ok"] is False, "reviewed export refused while blocking issues exist")
rep = api("POST", f"/api/assessments/{aid}/export", json={"mode": "draft"})
check(rep["ok"], "draft export always possible")
print("     ", save_report(aid, rep["report"], "isra_draft.docx"))

# analyst review: resolve pending/routed controls, approve findings
for cid, c in st["controls"].items():
    if c["applicability"] == "pending" or (c["applicability"] == "applicable" and c["validation"] == "pending") \
            or c.get("source") == "llm3_proposal":
        api("POST", f"/api/assessments/{aid}/isra/controls/{cid}", json={"validation": "Compliant",
                                                                         "reason": "Verified in walkthrough (test)."})
st = api("GET", f"/api/assessments/{aid}")["state"]
for f in st["findings"]:
    if f["review_status"] == "pending_review":
        if not f.get("risk_area"):
            api("POST", f"/api/assessments/{aid}/isra/findings/{f['finding_id']}",
                json={"changes": {"risk_area": "Access Control"}, "reason": "Analyst set risk area."})
        # no reason given: reasons are optional
        api("POST", f"/api/assessments/{aid}/isra/findings/{f['finding_id']}/review", json={"decision": "approved"})
from cisd.isra.catalogue import QA_ITEMS  # noqa: E402
api("POST", f"/api/assessments/{aid}/metadata", json={"changes": {
    "report_date": "2026-12-12", "doc_reference": "BSF/ISMS/RA/2026/0001",
    "doc_history": [{"version": "1.0", "date": "2026-12-12", "author": "Analyst One"}],
    "qa": {q: {"status": "Reviewed"} for q in QA_ITEMS}}, "reason": "test"})
g = api("GET", f"/api/assessments/{aid}/gates")
blocks = [i["message"] for i in g if i["level"] == "block"]
check(not blocks, "no blocking gates after review" + (f": {blocks}" if blocks else ""))
rep = api("POST", f"/api/assessments/{aid}/export", json={"mode": "reviewed"})
check(rep["ok"], "reviewed ISRA export produced")
if rep["ok"]:
    print("     ", save_report(aid, rep["report"], "isra_reviewed.docx"))
aud = api("GET", f"/api/assessments/{aid}/audit")
check(any(a["action"] == "review_finding" for a in aud) and any(a["action"] == "export_report" for a in aud), "audit trail recorded")

# ---------------------------------------------------------------------------------------------
print("== ISRA: questionnaire without answers -> no findings")
aid2 = api("POST", "/api/assessments", json={"type": "isra", "name": "Empty ISRA"})["state"]["assessment_id"]
items = [(EMPTY_XLSX, "technical_questionnaire")] if EMPTY_XLSX else []
blank = os.path.join(OUT, "samples", "blank_questionnaire.docx")
make_samples._doc(blank, "Technical questionnaire", ["Does the application enforce MFA?", "Is data encrypted at rest?"])
items.append((blank, "business_questionnaire"))
upload(aid2, items)
st2 = run_job(aid2, "full")
check(st2["findings"] == [], f"no findings generated from unanswered questionnaires ({len(st2['findings'])})")
check(not any(c["validation"] == "Non-Compliant" for c in st2["controls"].values()), "missing answers never become Non-Compliant")
check(st2["valuation"].get("criticality_status") != "final", "criticality stays pending without inputs")

# ---------------------------------------------------------------------------------------------
print("== PT: findings only from tester evidence")
pid = api("POST", "/api/assessments", json={"type": "pt", "name": "Treasury Dealing Platform PT"})["state"]["assessment_id"]
upload(pid, [(SAMPLES["pt_scope_questionnaire.docx"], "scope"), (SAMPLES["pt_testing_results.docx"], "testing_results")])
st = run_job(pid, "prepare")
names = [c["name"] for c in st["pt"]["candidates"]]
print("     candidates:", names)
check(not any("sql" in n.lower() for n in names), "vulnerability mentioned in the scope questionnaire is NOT a candidate")
check(st["pt"].get("findings", []) == [], "nothing becomes a finding without tester confirmation")
for c in st["pt"]["candidates"]:
    if c["kind"] == "raw_alert":
        api("POST", f"/api/assessments/{pid}/pt/candidates/{c['candidate_id']}/reject", json={"reason": "False positive (test)."})
    else:
        api("POST", f"/api/assessments/{pid}/pt/candidates/{c['candidate_id']}/confirm", json={"note": "Re-tested and reproduced."})
api("POST", f"/api/assessments/{pid}/pt/candidates", json={"name": "Clickjacking on login page",
                                                            "observation": "Login page can be framed.", "ratings": {"severity": "Low"}})
st = api("GET", f"/api/assessments/{pid}")["state"]
manual = next(c for c in st["pt"]["candidates"] if c["source"] == "manual")
api("POST", f"/api/assessments/{pid}/pt/candidates/{manual['candidate_id']}/confirm", json={})   # no note: it is optional
st = run_job(pid, "draft_all")
fs = st["pt"]["findings"]
check(len(fs) == 4, f"4 confirmed findings ({len(fs)})")
dg = api("GET", "/api/llm/test")
check({m["kind"] for m in dg.get("models", [])} == {"generation", "multimodal"} and all(m["ok"] for m in dg["models"]),
      "LLM test covers both the generation and the multimodal model")
check(api("GET", "/api/me")["multimodal_llm_id"].startswith("openai:"), "both model ids are registered")
wp = next(f for f in fs if f["name"].startswith("Weak password"))
check(wp["ratings"]["severity"]["value"] == "High" and wp["ratings"]["severity"]["source"] == "tester", "tester severity preserved")
se = next(f for f in fs if f["name"].startswith("Session"))
check(se["ratings"]["impact"].get("source") in ("llm2_proposal", None) and se["ratings"]["severity"]["value"] == "Medium",
      "missing rating only proposed, provided rating kept")
sc = st["pt"]["scope"]
check((sc.get("app_access") or {}).get("value") == "Internal Application", "scope comes from scope document facts")
check((sc.get("duration") or {}).get("value", {}).get("start") == "2026-12-01", "test dates from tester results")
rep = api("POST", f"/api/assessments/{pid}/export", json={"mode": "draft"})
check(rep["ok"], "PT draft export")
print("     ", save_report(pid, rep["report"], "pt_draft.docx"))

for f in fs:
    ch = {k: "Moderate" if k == "impact" else "Likely" if k == "likelihood" else "Medium"
          for k in ("severity", "impact", "likelihood") if f["ratings"][k]["value"] is None}
    ch["new_existing"] = "New"
    if not (f["fields"].get("owasp") or {}).get("value"):
        ch["owasp"] = "A05"
    if ch:
        api("POST", f"/api/assessments/{pid}/pt/findings/{f['finding_id']}", json={"changes": ch, "reason": "Tester rating."})
    api("POST", f"/api/assessments/{pid}/pt/findings/{f['finding_id']}/review", json={"decision": "approved", "reason": "Reviewed by tester (test)."})
api("POST", f"/api/assessments/{pid}/pt/tools", json={"tools": [{"name": t["name"], "description": t["description"]}
                                                                 for t in st["pt"]["tools"]], "reason": "Tester confirmed tools."})
for k, v in (sc or {}).items():
    if v.get("status") != "supported" and k in ("mode", "testing_type", "scope", "ip", "environment", "test_url", "app_name"):
        api("POST", f"/api/assessments/{pid}/pt/scope/{k}", json={"value": v.get("value") or "Full Application", "reason": "Tester."})
api("POST", f"/api/assessments/{pid}/metadata", json={"changes": {
    "report_date": "2026-12-12", "doc_reference": "BSF/ISMS/PT/2026/0007", "test_completed": True,
    "doc_history": [{"version": "1.0", "date": "2026-12-12", "author": "Tester One"}],
    "signoffs": {"technical_owner": {"name": "Tech Owner", "signoff": "Agreed"}}}, "reason": "test"})
g = api("GET", f"/api/assessments/{pid}/gates")
blocks = [i["message"] for i in g if i["level"] == "block"]
check(not blocks, "PT gates clear after tester review" + (f": {blocks}" if blocks else ""))
rep = api("POST", f"/api/assessments/{pid}/export", json={"mode": "reviewed"})
check(rep["ok"], "reviewed PT export produced")
if rep["ok"]:
    print("     ", save_report(pid, rep["report"], "pt_reviewed.docx"))

print("== PT: only questionnaires uploaded -> zero candidates")
pid2 = api("POST", "/api/assessments", json={"type": "pt", "name": "PT questionnaire only"})["state"]["assessment_id"]
items = [(SAMPLES["pt_scope_questionnaire.docx"], "scope"), (SAMPLES["isra_technical_questionnaire.docx"], "other")]
if EMPTY_XLSX:
    items.append((EMPTY_XLSX, "scope"))
upload(pid2, items)
st = run_job(pid2, "prepare")
check(st["pt"]["candidates"] == [], f"no finding candidates from questionnaires ({len(st['pt']['candidates'])})")
g = api("GET", f"/api/assessments/{pid2}/gates")
check(any("zero findings" in i["message"].lower() or "no confirmed" in i["message"].lower() for i in g if i["level"] == "block"),
      "export blocked until tester states the test completed with zero findings")

# ---------------------------------------------------------------------------------------------
print("== CR summariser / BRD gap detector")
with open(SAMPLES["cr_sample.docx"], "rb") as fh:
    r = tool_job("/api/tools/cr", {"cr": (io.BytesIO(fh.read()), "cr_sample.docx")})
check(r["status"] == "done" and "Key Scope" in (r.get("result") or "") and "<think>" not in r["result"], "CR summary job")
with open(SAMPLES["brd_sample.docx"], "rb") as b, open(SAMPLES["gap_questionnaire.xlsx"], "rb") as q:
    r = tool_job("/api/tools/gap", {"brd": (io.BytesIO(b.read()), "brd.docx"), "questionnaire": (io.BytesIO(q.read()), "q.xlsx")})
check(r["status"] == "done" and "|" in (r.get("result") or ""), "BRD gap job")

print("\nreports in", OUT)
shutil.rmtree(STORE, ignore_errors=True)
print("FAILED:" if FAILS else "ALL PASSED", *FAILS, sep="\n  ")
sys.exit(1 if FAILS else 0)
