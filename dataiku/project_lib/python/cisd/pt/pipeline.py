"""
Grey Box Penetration Testing pipeline.

Hard rule (fixes CISD comment #2): a vulnerability can appear in the report only
when it comes from testing evidence (documents with role testing_results /
tester_notes, or a manual tester entry) AND a tester confirmed it. Questionnaires,
scope documents and catalogue entries never create findings.
"""
import json

from ..config import (OWASP_2021, PT_CATALOGUE_SEED, PT_FINDING_SOURCE_ROLES, PT_HISTORY_ROLES, PT_IMPACT_CRITERIA,
                      PT_IMPACTS, PT_LIKELIHOOD_CRITERIA, PT_LIKELIHOODS, PT_POLICY_REFS, PT_SEVERITIES,
                      PT_SEVERITY_CRITERIA)
from ..facts import fact_lines, retrieve_blocks
from ..llm import complete_json
from ..storage import get_store
from ..util import norm_text, now_iso, seq_id, similarity

SCOPE_FIELDS = [
    ("app_name", "Application Name", "Full confirmed application name (reconcile aliases)."),
    ("test_url", "Test URL", "Actual URL(s) TESTED - not any URL mentioned in a BRD."),
    ("mode", "Mode of Test", "Actual mode, e.g. Application Penetration Testing."),
    ("app_access", "Application Access", "Internet Facing Application or Internal Application - confirmed, never inferred from a URL."),
    ("testing_type", "Testing Type", "Grey Box when confirmed; report other types as-is (template mismatch)."),
    ("scope", "Scope", "Actual tested modules/endpoints, or Full Application only if supported."),
    ("duration", "Duration", "Actual start and end dates of testing as {\"start\":\"YYYY-MM-DD\",\"end\":\"YYYY-MM-DD\"}."),
    ("ip", "IP Address", "Actual tested IP address(es) with their target association."),
    ("environment", "Enviroment", "Actual tested environment (UAT, Production ...)."),
]
CONTEXT_FIELDS = [
    ("location", "Testing location (e.g. BSF premises) if stated."),
    ("completion", "Was the test completed? Completed / In progress / unknown."),
    ("short_name", "Approved short application name if stated."),
]


# ---------------------------------------------------------------------------
# catalogue
# ---------------------------------------------------------------------------
def load_catalogue():
    store = get_store()
    cat = store.read_json("catalogue/pt_catalogue.json")
    if not cat:
        cat = {"entries": PT_CATALOGUE_SEED, "proposals": []}
        store.write_json("catalogue/pt_catalogue.json", cat)
    return cat


def retrieve_catalogue(name, cat=None):
    cat = cat or load_catalogue()
    n = norm_text(name)
    for e in cat["entries"]:
        if n == norm_text(e["name"]) or any(n == norm_text(a) for a in e.get("aliases", [])):
            return {"status": "exact", "entry": e, "candidates": [e]}
    scored = []
    for e in cat["entries"]:
        s = max([similarity(name, e["name"])] + [similarity(name, a) for a in e.get("aliases", [])] +
                [1.0 if norm_text(a) in n else 0.0 for a in e.get("aliases", []) if len(norm_text(a)) > 6])
        if s >= 0.25:
            scored.append((s, e))
    scored.sort(key=lambda x: -x[0])
    if scored:
        return {"status": "similar", "entry": None, "candidates": [e for _, e in scored[:3]],
                "scores": [round(s, 2) for s, _ in scored[:3]]}
    return {"status": "none", "entry": None, "candidates": []}


# ---------------------------------------------------------------------------
# candidates & confirmation
# ---------------------------------------------------------------------------
def build_candidates(state):
    facts = state["facts"]
    groups = {}
    for f in facts:
        roles = set(f.get("roles") or [])
        if not roles & PT_FINDING_SOURCE_ROLES:
            continue  # questionnaires / scope docs can never create findings
        if f.get("fact_type") not in ("finding", "raw_alert", "test_observation", "rating"):
            continue
        name = f.get("finding_ref") or (f.get("value") if f.get("fact_type") in ("finding", "raw_alert") else None)
        if not name:
            continue
        key = norm_text(name)
        g = groups.setdefault(key, {"name": str(name), "fact_ids": [], "types": set(), "verification": set()})
        g["fact_ids"].append(f["fact_id"])
        g["types"].add(f.get("fact_type"))
        if f.get("verification_status"):
            g["verification"].add(f["verification_status"])
    existing = state.setdefault("pt", {}).setdefault("candidates", [])
    by_key = {norm_text(c["name"]): c for c in existing}
    fmap = {f["fact_id"]: f for f in facts}
    for key, g in groups.items():
        ratings = {}
        for fid in g["fact_ids"]:
            f = fmap[fid]
            if f.get("fact_type") == "rating":
                attr = str(f["attribute"]).lower()
                for k in ("severity", "impact", "likelihood", "dread"):
                    if k in attr:
                        ratings[k] = {"value": f["value"], "fact_ids": [fid]}
        cand = by_key.get(key)
        if cand is None:
            cand = {"candidate_id": seq_id("C", [c["candidate_id"] for c in existing]), "name": g["name"],
                    "source": "document", "decision": "pending", "created_at": now_iso()}
            existing.append(cand)
            by_key[key] = cand
        cand.update({
            "fact_ids": sorted(set(cand.get("fact_ids", [])) | set(g["fact_ids"])),
            "kind": "raw_alert" if g["types"] == {"raw_alert"} else "tester_reported",
            "stated_verification": sorted(g["verification"]),
            "original_ratings": ratings,
            # every supporting fact was read from an image: the tester checks the text against the screenshot
            "from_ocr": all(fmap[fid].get("from_ocr") for fid in g["fact_ids"]),
        })
    # possible duplicates are flagged, never merged automatically
    for c in existing:
        c["possible_duplicates"] = [o["candidate_id"] for o in existing if o is not c and similarity(o["name"], c["name"]) >= 0.6]
    return existing


def add_manual_candidate(state, name, observation, ratings, actor):
    """Tester-entered finding (e.g. typed notes). Stored as tester-origin fact."""
    facts = state["facts"]
    fid = seq_id("F", [f["fact_id"] for f in facts])
    facts.append({"fact_id": fid, "attribute": "TEST_OBSERVATION", "entity": name, "value": observation,
                  "scope": {}, "assertion_type": "tester_observation", "fact_type": "test_observation",
                  "finding_ref": name, "roles": ["tester_notes"], "status": "explicitly_stated",
                  "origin": f"manual_entry:{actor}", "evidence": [{"block_ids": [], "excerpt": observation,
                                                                   "manual": True, "author": actor, "at": now_iso()}]})
    cands = state.setdefault("pt", {}).setdefault("candidates", [])
    cand = {"candidate_id": seq_id("C", [c["candidate_id"] for c in cands]), "name": name, "source": "manual",
            "decision": "pending", "fact_ids": [fid], "kind": "tester_reported", "stated_verification": [],
            "original_ratings": {k: {"value": v, "fact_ids": [fid], "manual": True} for k, v in (ratings or {}).items() if v},
            "created_at": now_iso(), "created_by": actor, "possible_duplicates": []}
    cands.append(cand)
    return cand


def _norm_choice(v, allowed):
    if v is None:
        return None
    s = norm_text(v)
    for a in allowed:
        if s == norm_text(a):
            return a
    for a in allowed:
        if norm_text(a) in s:
            return a
    return None


def confirm_candidate(state, candidate_id, actor, note, scope_note=None):
    cands = state["pt"]["candidates"]
    cand = next(c for c in cands if c["candidate_id"] == candidate_id)
    if not cand.get("fact_ids"):
        raise ValueError("A finding needs testing evidence (document facts or tester entry) before confirmation.")
    findings = state["pt"].setdefault("findings", [])
    if any(f["candidate_id"] == candidate_id for f in findings):
        raise ValueError("Candidate already confirmed.")
    cand["decision"] = "confirmed"
    cand["decided_by"], cand["decided_at"], cand["decision_note"] = actor, now_iso(), (note or "").strip() or None
    ratings = {}
    for k, allowed in (("severity", PT_SEVERITIES), ("impact", PT_IMPACTS), ("likelihood", PT_LIKELIHOODS)):
        o = cand.get("original_ratings", {}).get(k)
        if o and _norm_choice(o["value"], allowed):
            ratings[k] = {"value": _norm_choice(o["value"], allowed), "source": "tester", "fact_ids": o["fact_ids"],
                          "status": "provided", "reason": "Tester-provided rating preserved."}
        else:
            ratings[k] = {"value": None, "source": None, "fact_ids": [], "status": "missing", "reason": ""}
    if cand.get("original_ratings", {}).get("dread"):
        ratings["dread"] = {"value": cand["original_ratings"]["dread"]["value"], "source": "tester", "status": "provided"}
    match = retrieve_catalogue(cand["name"])
    f = {"finding_id": seq_id("PT", [x["finding_id"] for x in findings]), "candidate_id": candidate_id,
         "name": cand["name"], "fact_ids": list(cand["fact_ids"]), "verification_status": "confirmed",
         "confirmation": {"actor": actor, "at": now_iso(), "note": (note or "").strip() or None, "scope": scope_note},
         "fields": {}, "ratings": ratings,
         "risk_area": {"value": None, "source": None}, "new_existing": {"value": None, "source": None, "ref": None},
         "catalogue_match": {"status": match["status"], "id": match["entry"]["id"] if match["entry"] else None,
                             "candidates": [e["id"] for e in match["candidates"]]},
         "evidence_assets": [], "review_status": "draft", "stale": False, "history": [], "order": len(findings) + 1}
    propose_history_pt(f, state)
    findings.append(f)
    return f


def reject_candidate(state, candidate_id, actor, reason):
    cand = next(c for c in state["pt"]["candidates"] if c["candidate_id"] == candidate_id)
    if any(f["candidate_id"] == candidate_id for f in state["pt"].get("findings", [])):
        raise ValueError("Candidate is confirmed; remove the finding first.")
    cand.update({"decision": "rejected", "decided_by": actor, "decided_at": now_iso(), "decision_note": reason})
    return cand


def propose_history_pt(f, state):
    best, ref = 0.0, None
    for fact in state["facts"]:
        if not set(fact.get("roles") or []) & PT_HISTORY_ROLES:
            continue
        if fact.get("fact_type") not in ("history", "finding"):
            continue
        nm = fact.get("finding_ref") or fact.get("value")
        s = similarity(f["name"], nm)
        if s > best:
            best, ref = s, fact
    if ref and best >= 0.5:
        f["new_existing"]["proposal"] = {"value": "Existing", "fact_id": ref["fact_id"], "similarity": round(best, 2),
                                         "note": "Possible match in previous report (compare component & scope) - tester confirms."}
    else:
        f["new_existing"]["proposal"] = None


# ---------------------------------------------------------------------------
# LLM 2 - scope + context + tools
# ---------------------------------------------------------------------------
SCOPE_SYSTEM = """You are LLM 2 (report content) for a Grey Box Penetration Testing report.
Answer each FIELD from FACTS and ORIGINAL BLOCKS only. Each answer: value, status (supported|unknown|conflict),
reason (short), fact_ids. Testing scope describes the test that actually occurred: a BRD/application URL is not a
tested URL; do not infer exposure from a URL; do not use the report date as test dates. Missing -> unknown, value null.
Also list TOOLS actually used in this test (only those stated), each with a short factual description.
Return {"fields":[{"field_id":str,"value":any,"status":str,"reason":str,"fact_ids":[str]}],
"tools":[{"name":str,"version":str|null,"description":str,"fact_ids":[str]}]}
"""


def answer_scope(state, blocks):
    facts = state["facts"]
    known = {f["fact_id"] for f in facts}
    fields = [{"field_id": k, "label": lbl, "rule": rule} for k, lbl, rule in SCOPE_FIELDS] + \
             [{"field_id": k, "label": k, "rule": rule} for k, rule in CONTEXT_FIELDS]
    retrieved = {}
    for k, lbl, rule in SCOPE_FIELDS:
        for b in retrieve_blocks(blocks, lbl + " " + rule, k=3):
            retrieved[b["block_id"]] = b
    scope_facts = [f for f in facts if f.get("fact_type") in ("application_scope", "tool", "metadata", "stakeholder", None)]
    user = ("FIELDS:\n" + json.dumps(fields) + "\n\nFACTS:\n" + fact_lines(scope_facts) +
            "\n\nORIGINAL BLOCKS:\n" + "\n".join(f"[{b['block_id']}] {b['text']}" for b in retrieved.values()))
    ids = [f["field_id"] for f in fields]

    def validate(obj):
        got = {x.get("field_id") for x in obj.get("fields", [])}
        miss = [i for i in ids if i not in got]
        if miss:
            raise ValueError(f"missing fields {miss}")

    obj, meta = complete_json("LLM2_PT_SCOPE", SCOPE_SYSTEM, user, validate=validate)
    scope = {}
    for x in obj["fields"]:
        fids = [f for f in x.get("fact_ids") or [] if f in known]
        status = x.get("status") if x.get("status") in ("supported", "unknown", "conflict") else "unknown"
        if status == "supported" and not fids:
            status = "unknown"
        val = x.get("value") if status != "unknown" else None
        scope[x["field_id"]] = {"value": val, "ai_value": val, "status": status, "reason": x.get("reason", ""),
                                "fact_ids": fids, "origin": "llm2_extracted", "overridden": False}
    # chronology check for duration
    d = scope.get("duration", {}).get("value")
    if isinstance(d, dict) and d.get("start") and d.get("end") and str(d["end"]) < str(d["start"]):
        scope["duration"]["status"] = "conflict"
        scope["duration"]["reason"] += " End date precedes start date - tester must confirm."
    tools = []
    for t in obj.get("tools") or []:
        fids = [f for f in t.get("fact_ids") or [] if f in known]
        if not fids:
            continue  # never list unconfirmed tools
        tools.append({"name": t.get("name"), "version": t.get("version"), "description": t.get("description"),
                      "fact_ids": fids, "status": "proposed"})
    return scope, tools, meta


# ---------------------------------------------------------------------------
# LLM 2 - per finding drafting
# ---------------------------------------------------------------------------
DRAFT_SYSTEM = """You are LLM 2 drafting ONE confirmed penetration-testing finding for a bank report.
Use only the CONFIRMED FINDING facts/evidence, application context, catalogue guidance and policy references given.
- description: what was actually observed (component, conditions, measured values ONLY when in facts).
- impact_statement: plausible consequences for this application, conditional wording; never claim an attack or
  breach occurred.
- owasp_code: one of the allowed codes, or null when unclear (status pending).
- ratings: propose ONLY for ratings listed in MISSING_RATINGS, each with value from the allowed list or null when
  evidence is insufficient, and a reason. Never change provided ratings. Severity is NOT impact x likelihood.
- recommendation: adapt applicable catalogue guidance/policy refs; do not invent bank requirements, CVEs or versions.
  List the guidance ids and policy ref ids you used.
- risk_area: "Application Security" when the weakness is genuinely application security, otherwise propose.
- catalogue_decision: "exact"|"similar"|"none" for the CATALOGUE_CANDIDATES relevance (+ id used).
Return {"description":{"value":str,"fact_ids":[str],"reason":str},"impact_statement":{"value":str,"reason":str},
"owasp_code":{"value":str|null,"reason":str},"ratings":{"severity":{"value":str|null,"reason":str},
"impact":{"value":str|null,"reason":str},"likelihood":{"value":str|null,"reason":str}},
"recommendation":{"value":str,"guidance_refs":[str],"policy_refs":[str]},"risk_area":{"value":str,"reason":str},
"catalogue_decision":{"status":str,"id":str|null}}
"""


def draft_finding(state, finding, blocks):
    facts = {f["fact_id"]: f for f in state["facts"]}
    ffacts = [facts[x] for x in finding["fact_ids"] if x in facts]
    cat = load_catalogue()
    cands = [e for e in cat["entries"] if e["id"] in (finding["catalogue_match"].get("candidates") or [])]
    missing = [k for k in ("severity", "impact", "likelihood") if finding["ratings"][k]["value"] is None]
    scope = state["pt"].get("scope", {})
    ctx = {k: (scope.get(k) or {}).get("value") for k in ("app_name", "app_access", "environment", "scope")}
    block_ids = {b for f in ffacts for e in f["evidence"] for b in e["block_ids"]}
    src = [b for b in blocks if b["block_id"] in block_ids]
    user = ("CONFIRMED FINDING: " + finding["name"] +
            "\nPROVIDED RATINGS: " + json.dumps({k: v["value"] for k, v in finding["ratings"].items() if k != "dread"}) +
            "\nMISSING_RATINGS: " + json.dumps(missing) +
            "\nALLOWED: severity " + json.dumps(PT_SEVERITIES) + "; impact " + json.dumps(PT_IMPACTS) +
            "; likelihood " + json.dumps(PT_LIKELIHOODS) + "; owasp " + json.dumps(OWASP_2021) +
            "\nRATING CRITERIA (provisional): severity " + json.dumps(PT_SEVERITY_CRITERIA) + "; impact " +
            json.dumps(PT_IMPACT_CRITERIA) + "; likelihood " + json.dumps(PT_LIKELIHOOD_CRITERIA) +
            "\nAPPLICATION CONTEXT: " + json.dumps(ctx, default=str) +
            "\nFINDING FACTS:\n" + fact_lines(ffacts) +
            "\nSOURCE BLOCKS:\n" + "\n".join(f"[{b['block_id']}] {b['text']}" for b in src) +
            "\nCATALOGUE_CANDIDATES (guidance, not evidence):\n" + json.dumps(cands) +
            "\nPOLICY_REFS (provisional examples):\n" + json.dumps(PT_POLICY_REFS))
    known = set(facts)

    def validate(obj):
        for k in ("description", "impact_statement", "recommendation"):
            if not isinstance(obj.get(k), dict) or not obj[k].get("value"):
                raise ValueError(f"{k}.value is required")
        code = (obj.get("owasp_code") or {}).get("value")
        if code and code not in OWASP_2021:
            raise ValueError("owasp_code must be one of A01..A10 or null")
        for k, allowed in (("severity", PT_SEVERITIES), ("impact", PT_IMPACTS), ("likelihood", PT_LIKELIHOODS)):
            v = ((obj.get("ratings") or {}).get(k) or {}).get("value")
            if v is not None and v not in allowed:
                raise ValueError(f"rating {k} must be one of {allowed} or null")

    obj, meta = complete_json("LLM2_PT_FINDING", DRAFT_SYSTEM, user, validate=validate)
    fields = {
        "description": {"value": obj["description"]["value"], "fact_ids": [x for x in obj["description"].get("fact_ids") or [] if x in known],
                        "reason": obj["description"].get("reason", ""), "status": "draft", "origin": "llm2"},
        "impact_statement": {"value": obj["impact_statement"]["value"], "reason": obj["impact_statement"].get("reason", ""),
                             "status": "draft", "origin": "llm2"},
        "owasp": {"value": (obj.get("owasp_code") or {}).get("value"), "reason": (obj.get("owasp_code") or {}).get("reason", ""),
                  "status": "proposed" if (obj.get("owasp_code") or {}).get("value") else "pending", "origin": "llm2"},
        "recommendation": {"value": obj["recommendation"]["value"],
                           "guidance_refs": [g for g in obj["recommendation"].get("guidance_refs") or [] if any(g.startswith(e["id"]) for e in cat["entries"])],
                           "policy_refs": [p for p in obj["recommendation"].get("policy_refs") or [] if p in PT_POLICY_REFS],
                           "status": "proposed", "origin": "llm2"},
    }
    if not fields["description"]["fact_ids"]:
        fields["description"]["fact_ids"] = list(finding["fact_ids"])
    for k, v in fields.items():
        prev = finding["fields"].get(k)
        if prev and prev.get("origin") == "analyst":
            fields[k] = prev  # never overwrite reviewer edits
    finding["fields"] = fields
    merge_ratings(finding, obj.get("ratings") or {})
    ra = obj.get("risk_area") or {}
    if finding["risk_area"].get("source") != "analyst":
        finding["risk_area"] = {"value": ra.get("value") or "Application Security", "source": "llm2_proposal",
                                "reason": ra.get("reason", ""), "status": "provisional"}
    cd = obj.get("catalogue_decision") or {}
    finding["catalogue_match"]["llm_decision"] = cd
    finding["stale"] = False
    finding["drafted_at"] = now_iso()
    return meta


def merge_ratings(finding, proposals):
    """Tester-provided ratings are never overwritten; missing ones get proposals flagged for review."""
    for k in ("severity", "impact", "likelihood"):
        cur = finding["ratings"][k]
        if cur.get("source") in ("tester", "analyst") and cur.get("value"):
            continue
        p = proposals.get(k) or {}
        if p.get("value"):
            finding["ratings"][k] = {"value": p["value"], "source": "llm2_proposal", "status": "proposed",
                                     "reason": p.get("reason", ""), "fact_ids": []}
        else:
            finding["ratings"][k] = {"value": None, "source": None, "status": "pending",
                                     "reason": p.get("reason") or "Insufficient context - Pending Review.", "fact_ids": []}
    finding["rating_flags"] = rating_consistency(finding)


_RANK = {"Very High": 5, "High": 4, "Medium": 3, "Moderate": 3, "Low": 2, "Very Low": 1, "Info": 1,
         "Almost Certain": 5, "Likely": 4, "Rare": 2, "Very Rare": 1}


def rating_consistency(finding):
    r = finding["ratings"]
    s, i, l = (r[k]["value"] for k in ("severity", "impact", "likelihood"))
    if not (s and i and l):
        return []
    avg = (_RANK[i] + _RANK[l]) / 2
    if abs(_RANK[s] - avg) >= 2:
        return [f"Severity '{s}' looks inconsistent with Impact '{i}' / Likelihood '{l}' - tester to review (no auto-change)."]
    return []


# ---------------------------------------------------------------------------
# aggregation (Section 1.3)
# ---------------------------------------------------------------------------
def report_findings(state):
    fs = [f for f in state.get("pt", {}).get("findings", []) if f["verification_status"] == "confirmed" and not f.get("removed")]
    fs.sort(key=lambda f: f.get("order", 0))
    for n, f in enumerate(fs, start=1):
        f["number"] = n
    return fs


def summary(state):
    fs = report_findings(state)
    counts = {k: 0 for k in PT_SEVERITIES}
    pending = 0
    for f in fs:
        v = f["ratings"]["severity"]["value"]
        if v in counts:
            counts[v] += 1
        else:
            pending += 1
    total_confirmed = len(fs)
    rated = sum(counts.values())
    assert total_confirmed - rated == pending
    completed = (state.get("metadata", {}).get("test_completed") is True)
    words = {0: "zero", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}
    if total_confirmed == 0:
        para = ("During the penetration testing activity, no vulnerabilities were identified."
                if completed else "Testing results are pending: no confirmed findings have been recorded yet.")
    else:
        parts = [f"{words.get(c, c)} {k}" for k, c in counts.items() if c]
        noun = "vulnerability was" if total_confirmed == 1 else "vulnerabilities were"
        para = f"During the penetration testing activity, {words.get(total_confirmed, total_confirmed)} {noun} identified"
        para += (": " + ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1]) if parts else ""
        para += "."
        if pending:
            para += f" {pending} confirmed finding(s) are pending a severity rating."
    rows = [{"number": f["number"], "name": f["name"], "severity": f["ratings"]["severity"]["value"],
             "risk_area": f["risk_area"].get("value"), "impact": f["ratings"]["impact"]["value"],
             "likelihood": f["ratings"]["likelihood"]["value"], "new_existing": f["new_existing"].get("value"),
             "finding_id": f["finding_id"]} for f in fs]
    return {"counts": counts, "total": total_confirmed, "rated_total": rated, "pending_rating": pending,
            "paragraph": para, "rows": rows, "test_completed": completed}
