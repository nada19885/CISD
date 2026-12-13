"""
ISRA LLM 3 (security assessment) + Python validation (stage 6).

Findings can only be grounded in:
  * controls that are applicable and Non-Compliant (Python rules or confirmed decisions)
  * controls routed for complex assessment that LLM 3 proposes Non-Compliant
  * technical observations classified as gaps, VA counts, tester-confirmed PT findings
Application criticality drives applicability (which controls can produce gaps)
and is given to LLM 3 as impact context - never as an automatic severity floor.
"""
import json

from ..config import IMPACT_RUBRIC, ISRA_RISK_AREAS, LIKELIHOOD_RUBRIC, SETTINGS
from ..facts import fact_lines
from ..llm import complete_json
from ..util import now_iso, seq_id, similarity
from .answers import eff
from .catalogue import CONTROLS, GAP_TITLES, REFERENCE_FINDINGS, control_by_id
from .rules import answer_display, rating_label, severity

SYSTEM = """You are LLM 3 (security assessment) for a bank Information Security Risk Assessment.
Inputs: application context and its CALCULATED criticality, control evaluation results from deterministic rules,
technical observations, testing evidence, a provisional rating rubric and reference wording.
Tasks:
1. For every control in ROUTED_CONTROLS propose a validation (Compliant | Non-Compliant | NA) or "pending" when
   evidence is insufficient, with a short reason and fact_ids.
2. Draft DISTINCT risk candidates ONLY for: NON_COMPLIANT_CONTROLS, ROUTED_CONTROLS you propose Non-Compliant,
   GAP_OBSERVATIONS, and TESTING_EVIDENCE items. Never create a risk for a Compliant or NA control and never invent
   gaps. Group observations only if the risk scenario is genuinely the same.
For each risk: title (specific observed gap), description (risk scenario, not a confirmed attack), risk_area
(one of the allowed areas), impact_statement (plausible consequence for THIS application given its criticality,
data and users), impact 1-5 and likelihood 1-5 proposed SEPARATELY with reasons using the rubric (null when
evidence is insufficient - never guess 3), recommendation (feasible control improvement), related_questions (ids
from the basis lists), fact_ids.
Do not compute severity. Do not copy example severities.
Return {"control_decisions":[{"control_id":str,"proposed_validation":str,"reason":str,"fact_ids":[str]}],
"risks":[{"title":str,"related_questions":[str],"risk_area":str,"description":str,"impact_statement":str,
"impact":int|null,"impact_reason":str,"likelihood":int|null,"likelihood_reason":str,"recommendation":str,
"fact_ids":[str]}]}
"""


def _basis_items(state):
    controls = state.get("controls", {})
    nc, routed = [], []
    for c in CONTROLS:
        r = controls.get(c["id"])
        if not r or r["applicability"] != "applicable":
            continue
        a = state["answers"].get(c["id"], {})
        item = {"id": c["id"], "area": c["area"], "question": c["q"], "answer": answer_display(state, c["id"]),
                "rule": r["rule_id"], "basis": r["basis"], "reason": r["validation_reason"], "fact_ids": a.get("fact_ids", [])}
        if r["validation"] == "Non-Compliant":
            nc.append(item)
        elif r.get("route") == "llm3" and r["source"] == "rule":
            routed.append(item)
    gaps = []
    for i, o in enumerate(eff(state, "TECH_OBS") or []):
        if isinstance(o, dict) and str(o.get("nature", "")).lower() == "gap":
            gaps.append({"id": f"TECH_OBS:{i + 1}", "statement": o.get("statement")})
    testing = []
    va = eff(state, "VA_SUMMARY")
    if isinstance(va, dict) and va.get("report_available"):
        if any((va.get(k) or 0) > 0 for k in ("critical", "high")):
            testing.append({"id": "VA", "summary": va})
    for i, p in enumerate(eff(state, "PT_FINDINGS") or []):
        if isinstance(p, dict) and p.get("name"):
            testing.append({"id": f"PT:{i + 1}", "finding": p})
    return nc, routed, gaps, testing


def _context(state):
    val = state.get("valuation", {})
    return {
        "application": eff(state, "APP_NAME"),
        "description": eff(state, "APP_DESC"),
        "criticality": val.get("criticality") or "pending",
        "criticality_explanation": val.get("explanation"),
        "valuation_inputs": {p["label"]: p["value"] for p in val.get("params", [])},
        "intended_users": eff(state, "APP_INTENDED_USERS"),
    }


def _assess_batch(state, ctx, nc, routed, gaps, testing):
    """One LLM 3 call over a small batch of basis items (keeps each answer short enough not to be cut off)."""
    fact_ids = set()
    for x in nc + routed:
        fact_ids.update(x["fact_ids"])
    rel_facts = [f for f in state["facts"] if f["fact_id"] in fact_ids or f["attribute"].startswith(("TECH_OBS", "OTHER_", "PROCESS"))]
    user = ("APPLICATION_CONTEXT:\n" + json.dumps(ctx, ensure_ascii=False, default=str) +
            "\n\nNON_COMPLIANT_CONTROLS:\n" + json.dumps(nc, ensure_ascii=False) +
            "\n\nROUTED_CONTROLS:\n" + json.dumps(routed, ensure_ascii=False) +
            "\n\nGAP_OBSERVATIONS:\n" + json.dumps(gaps, ensure_ascii=False) +
            "\n\nTESTING_EVIDENCE:\n" + json.dumps(testing, ensure_ascii=False, default=str) +
            "\n\nALLOWED_RISK_AREAS: " + ", ".join(ISRA_RISK_AREAS) +
            "\n\nIMPACT_RUBRIC (provisional, NIST SP 800-30 inspired):\n" + json.dumps(IMPACT_RUBRIC) +
            "\nLIKELIHOOD_RUBRIC:\n" + json.dumps(LIKELIHOOD_RUBRIC) +
            "\n\nREFERENCE_WORDING (examples only, do not copy severities):\n" + json.dumps(REFERENCE_FINDINGS) +
            "\n\nRELEVANT_FACTS:\n" + fact_lines(rel_facts))
    known_facts = {f["fact_id"] for f in state["facts"]}
    routed_ids = {x["id"] for x in routed}
    ignored = []

    def validate(obj, final=False):
        if not isinstance(obj, dict) or not isinstance(obj.get("risks"), list):
            raise ValueError("must return control_decisions and risks")
        # Decisions are only accepted for ROUTED_CONTROLS. A decision for any other control (e.g. one the rules already
        # evaluated) is ignored, not retried: the deterministic rule result stands.
        kept = []
        for d in obj.get("control_decisions") or []:
            if isinstance(d, dict) and d.get("control_id") in routed_ids:
                kept.append(d)
            else:
                ignored.append(d.get("control_id") if isinstance(d, dict) else None)
        obj["control_decisions"] = kept
        nc_after = {x["id"] for x in nc} | {d["control_id"] for d in kept if d.get("proposed_validation") == "Non-Compliant"}
        basis_ok = nc_after | {x["id"] for x in gaps + testing}
        good_risks = []
        for r in obj["risks"]:
            # a risk may only relate to real basis ids: unknown ids are dropped, a risk with none left is rejected
            # (retried; on the last attempt it is dropped - a risk without a real basis is never kept)
            rel = [q for q in (r.get("related_questions") or []) if q in basis_ok]
            if not rel:
                if final:
                    ignored.append("risk:" + str(r.get("title"))[:60])
                    continue
                raise ValueError(f"risk '{r.get('title')}' must relate only to basis ids {sorted(basis_ok)[:12]}")
            r["related_questions"] = rel
            for k in ("impact", "likelihood"):
                v = r.get(k)
                if v is not None and (not isinstance(v, int) or not 1 <= v <= 5):
                    if final:
                        r[k] = None  # unrated: the analyst sets it
                    else:
                        raise ValueError(f"{k} must be integer 1-5 or null")
            good_risks.append(r)
        obj["risks"] = good_risks

    obj, meta = complete_json("LLM3_ISRA_RISK", SYSTEM, user, validate=validate)
    if ignored:
        meta["ignored_decisions"] = [str(x) for x in ignored]
    decisions = {}
    for d in obj.get("control_decisions") or []:
        decisions[d["control_id"]] = {"proposed_validation": d.get("proposed_validation"), "reason": d.get("reason"),
                                      "fact_ids": [f for f in d.get("fact_ids") or [] if f in known_facts],
                                      "origin": "llm3", "at": now_iso()}
    findings = [_finding_from(r, known_facts, "llm3") for r in obj["risks"]]
    return decisions, findings, meta


def run_risk_assessment(state, only_controls=None, on_progress=None):
    """Returns (control_decisions, new_findings, meta). Does not mutate state.
    The basis items are assessed in batches (SETTINGS['llm3_batch_size']) so each model answer stays short."""
    nc, routed, gaps, testing = _basis_items(state)
    if only_controls:
        nc = [x for x in nc if x["id"] in only_controls]
        routed = [x for x in routed if x["id"] in only_controls]
        gaps, testing = [], []
    if not (nc or routed or gaps or testing):
        return {}, [], {"skipped": "no gaps or routed controls"}
    ctx = _context(state)
    tagged = ([("nc", x) for x in nc] + [("routed", x) for x in routed] +
              [("gap", x) for x in gaps] + [("test", x) for x in testing])
    size = max(1, int(SETTINGS.get("llm3_batch_size", 5)))
    batches = [tagged[i:i + size] for i in range(0, len(tagged), size)]
    decisions, findings, metas = {}, [], []
    for n, batch in enumerate(batches, start=1):
        if on_progress:
            on_progress(f"risk assessment: batch {n}/{len(batches)}")
        pick = lambda kind: [x for k, x in batch if k == kind]  # noqa: E731
        d, f, m = _assess_batch(state, ctx, pick("nc"), pick("routed"), pick("gap"), pick("test"))
        decisions.update(d)
        findings.extend(f)
        metas.append(m)
    return decisions, findings, metas


def _finding_from(r, known_facts, origin):
    area = r.get("risk_area") if r.get("risk_area") in ISRA_RISK_AREAS else None
    f = {
        "finding_id": None, "title": (r.get("title") or "").strip(), "related_questions": r.get("related_questions") or [],
        "risk_area": area, "risk_area_proposed": r.get("risk_area"),
        "description": r.get("description") or "", "impact_statement": r.get("impact_statement") or "",
        "impact": r.get("impact"), "impact_reason": r.get("impact_reason") or "",
        "likelihood": r.get("likelihood"), "likelihood_reason": r.get("likelihood_reason") or "",
        "recommendation": r.get("recommendation") or "",
        "fact_ids": [x for x in r.get("fact_ids") or [] if x in known_facts],
        "rating_basis": "provisional_rubric", "origin": origin, "review_status": "pending_review",
        "new_existing": None, "existing_ref": None, "workflow_status": None,
        "stale": False, "stale_reason": None, "edited": False, "created_at": now_iso(), "history": [],
    }
    recompute_finding(f)
    return f


def recompute_finding(f):
    sev, score = severity(f.get("impact"), f.get("likelihood"))
    f["severity"], f["score"] = sev, score
    f["impact_label"] = rating_label("impact", f.get("impact")) if f.get("impact") else None
    f["likelihood_label"] = rating_label("likelihood", f.get("likelihood")) if f.get("likelihood") else None
    return f


def stub_for_control(cid, state):
    c = control_by_id(cid)
    ref = REFERENCE_FINDINGS.get(cid, {})
    title = ref.get("title") or GAP_TITLES.get(cid) or f"{c['area']}: control requirement not met ({cid})"
    a = state["answers"].get(cid, {})
    return _finding_from({
        "title": title, "related_questions": [cid], "risk_area": ref.get("risk_area") or c["area"],
        "description": f"Control {cid} was evaluated Non-Compliant. Reported answer: {answer_display(state, cid) or 'n/a'}. "
                       f"{state['controls'][cid]['validation_reason']}",
        "impact_statement": "", "impact": None, "likelihood": None,
        "recommendation": ref.get("recommendation", ""), "fact_ids": a.get("fact_ids", []),
    }, {f["fact_id"] for f in state["facts"]}, "stub_pending_drafting")


def propose_history(f, state):
    hist = eff(state, "HISTORY") or []
    best, ref = 0.0, None
    for h in hist:
        if not isinstance(h, dict):
            continue
        s = similarity(f["title"], h.get("title"))
        if s > best:
            best, ref = s, h
    if ref and best >= 0.45:
        f["new_existing_proposal"] = {"value": "Existing", "ref": ref.get("risk_id"), "similarity": round(best, 2),
                                      "note": "Proposed from historical findings - analyst must confirm."}
    else:
        f["new_existing_proposal"] = None


def integrate_findings(state, new_findings, only_controls=None):
    """
    Merges LLM 3 output into state['findings'] without silently discarding reviewed work:
      * approved / analyst-edited findings are kept
      * previous unreviewed AI findings for the same basis are superseded (kept in history)
      * every applicable Non-Compliant control gets at least one finding (stub if needed)
    """
    existing = state.setdefault("findings", [])
    superseded = state.setdefault("superseded_findings", [])
    keep = []
    for f in existing:
        touched = (only_controls is None) or bool(set(f["related_questions"]) & set(only_controls))
        if touched and f["origin"] in ("llm3", "stub_pending_drafting") and not f.get("edited") \
                and f["review_status"] == "pending_review":
            f["superseded_at"] = now_iso()
            superseded.append(f)
        else:
            keep.append(f)
    covered = {q for f in keep if f["review_status"] != "rejected" for q in f["related_questions"]}
    for nf in new_findings:
        # duplicate of a kept finding with same basis?
        if any(set(nf["related_questions"]) == set(k["related_questions"]) for k in keep):
            continue
        nf["finding_id"] = seq_id("R", [x["finding_id"] for x in keep + superseded if x.get("finding_id")])
        propose_history(nf, state)
        keep.append(nf)
        covered.update(nf["related_questions"])
    for cid, r in state.get("controls", {}).items():
        if r["applicability"] == "applicable" and r["validation"] == "Non-Compliant" and cid not in covered:
            if only_controls is not None and cid not in only_controls:
                continue
            st = stub_for_control(cid, state)
            st["finding_id"] = seq_id("R", [x["finding_id"] for x in keep + superseded if x.get("finding_id")])
            propose_history(st, state)
            keep.append(st)
    state["findings"] = keep
    return state
