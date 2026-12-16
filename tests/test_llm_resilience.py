"""A flaky model must not fail a whole stage: bounded retries, then safe repair (never invented content)."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "dataiku", "project_lib", "python"))
os.environ.setdefault("CISD_LOCAL_STORE", os.path.join(os.environ.get("TMPDIR", "/tmp"), "cisd_resilience_store"))

from cisd import llm  # noqa: E402
from cisd.config import SETTINGS  # noqa: E402
from cisd.isra import answers, risk  # noqa: E402

fails = []


def check(ok, msg):
    print(("  ok   " if ok else "  FAIL ") + msg)
    if not ok:
        fails.append(msg)


# ---- LLM 3: decisions for non-routed controls are ignored, truncated JSON is retried, work is batched -------------
def item(i, kind):
    return {"id": f"{kind}{i:02d}", "area": "Access Control", "question": "q", "answer": "a", "rule": "r", "basis": "D",
            "reason": "x", "fact_ids": []}


NC = [item(i, "AC") for i in range(1, 8)]          # 7 non-compliant controls -> 2 batches of 5/2
ROUTED = [item(1, "RT")]
risk._basis_items = lambda state: (NC, ROUTED, [], [])

calls = []


def fake(system, user):
    calls.append(user)
    n = len(calls)
    if n == 1:
        return '{"control_decisions": [], "risks": [{"title": "cut off'   # truncated reply
    nc_ids = [x["id"] for x in json.loads(user.split("NON_COMPLIANT_CONTROLS:\n")[1].split("\n\nROUTED_CONTROLS")[0])]
    routed = json.loads(user.split("ROUTED_CONTROLS:\n")[1].split("\n\nGAP_OBSERVATIONS")[0])
    out = {"control_decisions": [{"control_id": "AC02", "proposed_validation": "Non-Compliant", "reason": "r", "fact_ids": []}]
           + [{"control_id": r["id"], "proposed_validation": "Compliant", "reason": "ok", "fact_ids": []} for r in routed],
           "risks": [{"title": "Gap " + nc_ids[0], "related_questions": [nc_ids[0], "INVENTED99"], "risk_area": "Access Control",
                      "description": "d", "impact_statement": "i", "impact": 3, "impact_reason": "r", "likelihood": 2,
                      "likelihood_reason": "r", "recommendation": "x", "fact_ids": []}]}
    return json.dumps(out)


llm.set_backend(fake)
state = {"facts": [], "valuation": {}, "answers": {}, "controls": {}}
dec, finds, meta = risk.run_risk_assessment(state)
check(len(meta) == 2, f"7 + 1 items are assessed in {len(meta)} batches of at most {SETTINGS['llm3_batch_size']}")
check(meta[0]["attempts"] == 2, "a cut-off reply is retried (attempts: %s)" % meta[0]["attempts"])
check("AC02" not in dec and "RT01" in dec, "decision for a control that is not routed (AC02) is ignored, routed one kept")
check(all("INVENTED99" not in f["related_questions"] for f in finds) and len(finds) == 2, "invented basis ids are dropped from findings")
check(any(m.get("ignored_decisions") for m in meta), "ignored decisions are recorded in the job meta")

# ---- LLM 3: a risk that relates to nothing real is retried, then dropped (never kept, never fails the stage) ---------
n_bad = []
def fake_bad(s, u):
    n_bad.append(1)
    return json.dumps({"control_decisions": [], "risks": [{"title": "x", "related_questions": ["NOPE"], "impact": None}]})
llm.set_backend(fake_bad)
dec2, finds2, meta2 = risk.run_risk_assessment(state)
check(finds2 == [] and len(n_bad) == 6, f"risk without a real basis is retried then dropped, stage still completes ({len(n_bad)} calls, 0 findings)")

# ---- LLM 2: unanswered questions become unknown on the last attempt, not a failed job ------------------------------
v = answers._validate_factory(["Q1", "Q2"], set(), set())
obj = {"answers": [{"question_id": "Q1", "status": "answered"}]}
try:
    v(obj)
    check(False, "missing answer must be rejected before the last attempt")
except ValueError:
    check(True, "missing answer is rejected (retry) before the last attempt")
v(obj, final=True)
q2 = [a for a in obj["answers"] if a["question_id"] == "Q2"]
check(q2 and q2[0]["status"] == "unknown", "on the last attempt the missing question is recorded as unknown")

# ---- LLM 1: uncited facts are retried, then dropped (never kept) -----------------------------------------------------
from cisd import facts  # noqa: E402

blocks = [{"block_id": "B1", "document_id": "D1", "kind": "paragraph", "text": "Hosted on RHEL 8.", "role": "technical_questionnaire"}]
good = {"attribute": "APP_OS", "value": "RHEL 8", "block_ids": ["B1"], "excerpt": "RHEL 8", "assertion_type": "stated"}
bad = {"attribute": "DATA_ELEMENTS", "value": "x", "block_ids": [], "assertion_type": "stated"}
seq = []


def fake1(system, user):
    seq.append(1)
    return json.dumps({"facts": [good, bad]})


llm.set_backend(fake1)
st = {"facts": [], "assessment_id": "Atest", "documents": []}
try:
    out = facts.extract_facts(st, blocks, "isra")
    got = out[0]
    check(len(seq) == 3, f"uncited fact triggers the bounded retries ({len(seq)} calls)")
    check([f["attribute"] for f in got] == ["APP_OS"], "after the last attempt the uncited fact is dropped, the cited one kept")
except Exception as e:  # noqa: BLE001
    check(False, "fact extraction raised: %r" % e)

# ---- a stray backslash from the model is repaired, not retried ------------------------------------------------------
cases = [(r'{"a": "C:\Program Files\x"}', "C:\\Program Files\\x"), (r'{"a": "x\\_y \_z"}', "x\\_y \\_z"),
         (r'{"a": "caf\u00e9 \u12"}', "caf\u00e9 \\u12"), (r'{"a": "l1\nl2 \"q\""}', 'l1\nl2 "q"')]
check(all(llm.extract_json(raw)["a"] == want for raw, want in cases),
      "invalid \\escape (Windows paths, \\_) is kept as a literal backslash; valid escapes are unchanged")
calls.clear()
llm.set_backend(lambda system, user: (calls.append(1), r'{"answers": [{"path": "C:\inetpub\wwwroot"}]}')[1])
obj, m = llm.complete_json("T", "s", "u")
check(m["attempts"] == 1 and obj["answers"][0]["path"] == "C:\\inetpub\\wwwroot", "such a reply needs no retry")

# ---- structured answers nested one level too deep ({"value": "{...}"}) are flattened --------------------------------
from cisd.isra import rules  # noqa: E402

nested = '{"admin_days":null,"enforced":"No","regular_days":null}'
env = answers._envelope({"question_id": "AC03", "status": "answered", "answer": {"value": nested}, "fact_ids": ["F1"]},
                        {"F1"}, {}, [{"fact_id": "F1", "evidence": []}])
check(env["value"] == {"admin_days": None, "enforced": "No", "regular_days": None}, "a nested JSON answer is flattened when stored")
old_state = {"answers": {"AC03": {"status": "answered", "value": {"value": nested}}}}   # saved before the fix
r = rules.evaluate_control("AC03", old_state, {"ad": "Hybrid", "internal": True, "external": True})
check(r["validation"] == "Non-Compliant" and "not enforced" in r["validation_reason"],
      "AC03 'enforced: No' inside a nested answer is read by the rule (Non-Compliant, not 'not reported')")
check(rules.answer_display(old_state, "AC03") == "Not enforced", "the report shows 'Not enforced', not JSON")
check(answers.unwrap_answer({"value": "Yes", "detail": "x"}) == {"value": "Yes", "detail": "x"}, "normal answers are unchanged")

print("\nALL PASSED" if not fails else "\nFAILED: %d" % len(fails))
sys.exit(1 if fails else 0)
