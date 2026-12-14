"""
Deterministic stand-in for the LLM Mesh model, for local development and automated tests ONLY.

It dispatches on the `TASK:` line and answers strictly from the prompt contents:
  * LLM1 (facts): turns source lines of the form `KEY: value` into facts citing their block id.
    Lines that are not in that form produce no fact, so an empty questionnaire yields no facts.
  * LLM2 (answers / scope / drafting): answers only from facts whose attribute matches the question.
  * LLM3 (risk): one risk per Non-Compliant control in the prompt, impact/likelihood from a fixed rubric.
It never invents values, which makes it suitable to verify the "no hallucinated findings" behaviour.

`mock_vision` stands in for the multimodal (OCR) model: a test image carries its own "transcription" in a PNG text
chunk named `cisd_ocr`; any other image has no text.
"""
import json
import re

BLOCK = re.compile(r"^\[(B\d+)\] \(doc (D\d+), role ([a-z_]+)\) (.*)$")
FACT = re.compile(r"^(F\d+) \| ([^|]+?) \| entity=(.*?) \| value=(.*?) \| (\S+) \| env=(\S+)(?: finding=(.*?))?(?: CONFLICT=\S+)? \| blocks=(.*)$")
HEADING = re.compile(r"^\[[^\]]*\]\s*")
KV = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_ ]{1,40}?)\s*:\s*(.+)$")


def _task(system):
    m = re.search(r"TASK: (\S+)", system)
    return m.group(1) if m else ""


def _section(user, name):
    m = re.search(name + r":?\n(.*?)(?:\n\n[A-Z_ ]+(?:\(.*?\))?:\n|\Z)", user, re.S)
    return m.group(1) if m else ""


def _json_after(user, label):
    i = user.find(label)
    if i < 0:
        return None
    j = user.find("\n", i)
    rest = user[j + 1:]
    dec = json.JSONDecoder()
    try:
        obj, _ = dec.raw_decode(rest.lstrip())
        return obj
    except ValueError:
        return None


def _value(v):
    v = v.strip()
    try:
        return json.loads(v)
    except ValueError:
        return v


def _facts(user):
    out = []
    for line in user.splitlines():
        m = FACT.match(line.strip())
        if m:
            out.append({"fact_id": m.group(1), "attribute": m.group(2).strip(), "entity": m.group(3),
                        "value": _value(m.group(4)), "finding_ref": (m.group(7) or "").strip() or None})
    return out


# ---------------------------------------------------------------------------
def llm1_isra(user):
    facts = []
    for line in user.splitlines():
        m = BLOCK.match(line)
        if not m:
            continue
        bid, _doc, _role, text = m.groups()
        kv = KV.match(HEADING.sub("", text))
        if not kv or "UNANSWERED" in text or "UNKNOWN" in text:
            continue
        key, val = kv.group(1).strip().upper().replace(" ", "_"), kv.group(2).strip()
        facts.append({"attribute": key, "entity": "application", "value": _value(val), "scope": {},
                      "assertion_type": "planned_requirement" if key.startswith("PLANNED") else "reported_current_state",
                      "block_ids": [bid], "excerpt": val[:60]})
    return {"facts": facts}


def llm1_pt(user):
    facts = []
    for line in user.splitlines():
        m = BLOCK.match(line)
        if not m:
            continue
        bid, _doc, role, text = m.groups()
        kv = KV.match(HEADING.sub("", text))
        if not kv:
            continue
        key, val = kv.group(1).strip().upper(), kv.group(2).strip()
        base = {"block_ids": [bid], "excerpt": val[:60], "scope": {}, "assertion_type": "tester_observation",
                "verification_status": None, "entity": "application"}
        if key == "FINDING":
            parts = [p.strip() for p in val.split("|")]
            name = parts[0]
            facts.append(dict(base, fact_type="finding", attribute="FINDING", value=name, finding_ref=name,
                              verification_status="confirmed", excerpt=name))
            for p in parts[1:]:
                if ":" not in p:
                    continue
                k, v = [x.strip() for x in p.split(":", 1)]
                if k.lower() in ("severity", "impact", "likelihood", "dread"):
                    facts.append(dict(base, fact_type="rating", attribute=k.upper(), value=v, finding_ref=name, excerpt=v))
                elif k.lower() == "observation":
                    facts.append(dict(base, fact_type="test_observation", attribute="OBSERVATION", value=v, finding_ref=name, excerpt=v[:60]))
        elif key == "ALERT":
            facts.append(dict(base, fact_type="raw_alert", attribute="ALERT", value=val, finding_ref=val, verification_status="unconfirmed"))
        elif key == "PREVIOUS FINDING":
            facts.append(dict(base, fact_type="history", attribute="PREVIOUS_FINDING", value=val, finding_ref=val))
        elif key == "TOOL":
            facts.append(dict(base, fact_type="tool", attribute="TOOL", value=val, finding_ref=None))
        else:
            facts.append(dict(base, fact_type="application_scope", attribute=key.replace(" ", "_"), value=_value(val),
                              finding_ref=None, assertion_type="reported_current_state"))
    return {"facts": facts}


def llm2_isra(user):
    qs = _json_after(user, "QUESTIONS:") or []
    facts = _facts(user)
    by_attr = {}
    for f in facts:
        by_attr.setdefault(f["attribute"].upper(), []).append(f)
    answers = []
    for q in qs:
        hits = by_attr.get(q["question_id"].upper(), [])
        vals = {json.dumps(h["value"], sort_keys=True) for h in hits}
        if not hits:
            answers.append({"question_id": q["question_id"], "answer": None, "explanation": "No supporting fact.",
                            "fact_ids": [], "evidence_block_ids": [], "status": "unknown", "alternatives": []})
        elif len(vals) > 1:
            answers.append({"question_id": q["question_id"], "answer": None, "explanation": "Sources disagree.",
                            "fact_ids": [h["fact_id"] for h in hits], "evidence_block_ids": [], "status": "conflict",
                            "alternatives": [{"answer": h["value"], "fact_ids": [h["fact_id"]]} for h in hits]})
        else:
            answers.append({"question_id": q["question_id"], "answer": hits[0]["value"],
                            "explanation": "Stated in the questionnaire.", "fact_ids": [h["fact_id"] for h in hits],
                            "evidence_block_ids": [], "status": "answered", "alternatives": []})
    return {"answers": answers}


def llm3_isra(user):
    nc = _json_after(user, "NON_COMPLIANT_CONTROLS:") or []
    routed = _json_after(user, "ROUTED_CONTROLS:") or []
    ctx = _json_after(user, "APPLICATION_CONTEXT:") or {}
    high = ctx.get("criticality") in ("Crown Jewel", "High")
    risks = [{"title": f"{c['area']} control gap: {c['id']}", "related_questions": [c["id"]], "risk_area": c["area"],
              "description": f"Reported answer '{c['answer']}' does not meet the requirement ({c['reason']}).",
              "impact_statement": f"Weakness in {c['area'].lower()} for a {ctx.get('criticality')} application.",
              "impact": 4 if high else 3, "impact_reason": "Criticality and data sensitivity.",
              "likelihood": 3, "likelihood_reason": "Control absent; exploitation requires access.",
              "recommendation": "Implement the control as required by the applicable BSF standard.",
              "fact_ids": c.get("fact_ids", [])} for c in nc]
    decisions = [{"control_id": c["id"], "proposed_validation": "pending", "reason": "Insufficient evidence (mock).",
                  "fact_ids": []} for c in routed]
    return {"control_decisions": decisions, "risks": risks}


def llm2_pt_scope(user):
    fields = _json_after(user, "FIELDS:") or []
    facts = _facts(user)
    alias = {"app_name": "APPLICATION_NAME", "test_url": "TEST_URL", "mode": "MODE", "app_access": "APPLICATION_ACCESS",
             "testing_type": "TESTING_TYPE", "scope": "SCOPE", "ip": "IP_ADDRESS", "environment": "ENVIRONMENT",
             "location": "LOCATION", "completion": "COMPLETION", "short_name": "SHORT_NAME"}
    by = {f["attribute"].upper(): f for f in facts}
    out = []
    for fld in fields:
        fid = fld["field_id"]
        if fid == "duration":
            s, e = by.get("START_DATE"), by.get("END_DATE")
            if s and e:
                out.append({"field_id": fid, "value": {"start": s["value"], "end": e["value"]}, "status": "supported",
                            "reason": "Stated test dates.", "fact_ids": [s["fact_id"], e["fact_id"]]})
                continue
        f = by.get(alias.get(fid, fid.upper()))
        out.append({"field_id": fid, "value": f["value"] if f else None, "status": "supported" if f else "unknown",
                    "reason": "Stated." if f else "Not in evidence.", "fact_ids": [f["fact_id"]] if f else []})
    tools = [{"name": f["value"], "version": None, "description": "Used during testing (stated).", "fact_ids": [f["fact_id"]]}
             for f in facts if f["attribute"].upper() == "TOOL"]
    return {"fields": out, "tools": tools}


def llm2_pt_finding(user):
    m = re.search(r"CONFIRMED FINDING: (.*)", user)
    name = m.group(1).strip() if m else "finding"
    mm = re.search(r"MISSING_RATINGS: (\[.*?\])", user)
    missing = json.loads(mm.group(1)) if mm else []
    obs = [f for f in _facts(user) if f["attribute"].upper() in ("OBSERVATION", "TEST_OBSERVATION")]
    desc = obs[0]["value"] if obs else f"{name} was confirmed by the tester."
    low = name.lower()
    code = "A07" if any(w in low for w in ("password", "session", "auth")) else "A05" if "config" in low or "ip" in low else None
    ratings = {k: {"value": None, "reason": "Insufficient context (mock)."} for k in ("severity", "impact", "likelihood")}
    if "impact" in missing:
        ratings["impact"] = {"value": "Moderate", "reason": "Contained to user sessions (mock proposal)."}
    return {"description": {"value": f"During testing, {desc}", "fact_ids": [f["fact_id"] for f in obs], "reason": "observed"},
            "impact_statement": {"value": "An attacker may be able to abuse this weakness, depending on account privileges.", "reason": ""},
            "owasp_code": {"value": code, "reason": "keyword"},
            "ratings": {k: v for k, v in ratings.items() if k in missing},
            "recommendation": {"value": "Remediate in line with the applicable approved security standard.", "guidance_refs": [], "policy_refs": []},
            "risk_area": {"value": "Application Security", "reason": "application weakness"},
            "catalogue_decision": {"status": "none", "id": None}}


def mock_complete(system, user):
    t = _task(system)
    if t == "LLM1_FACTS_ISRA":
        obj = llm1_isra(user)
    elif t == "LLM1_FACTS_PT":
        obj = llm1_pt(user)
    elif t.startswith("LLM2_ISRA_ANSWERS"):
        obj = llm2_isra(user)
    elif t == "LLM3_ISRA_RISK":
        obj = llm3_isra(user)
    elif t == "LLM2_PT_SCOPE":
        obj = llm2_pt_scope(user)
    elif t == "LLM2_PT_FINDING":
        obj = llm2_pt_finding(user)
    elif t == "CR_SUMMARY":
        return ("<think>internal</think>## 1. Key Scope Details\n- Mock summary of the change request.\n\n"
                "## 2. Core Security Implications\n- **API** changes reviewed.\n\n## 3. Main Summary Points\n1. Mock output.")
    elif t == "BRD_GAP":
        return ("| BRD System Description | Questionnaire Response | Identified Gap / Inconsistency | Risk Severity |\n"
                "|---|---|---|---|\n| MFA required for customers | MFA: No | BRD requires MFA but questionnaire says none | High |")
    else:
        raise RuntimeError(f"mock LLM: unknown task {t}")
    return "<think>mock reasoning</think>\n```json\n" + json.dumps(obj) + "\n```"


def mock_vision(system, text, image, mime):
    """Deterministic OCR stand-in: the PNG text chunk `cisd_ocr` of the image, the diagnostics test code, or NO_TEXT."""
    if _task(system) == "OCR_SELFTEST":
        return "CISD 7351"
    try:
        import io
        from PIL import Image
        t = Image.open(io.BytesIO(image)).info.get("cisd_ocr")
        if t:
            return "<think>mock</think>" + t
    except Exception:  # noqa: BLE001
        pass
    return "NO_TEXT"
