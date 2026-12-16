"""
ISRA LLM 2 - report question answering from the atomic fact repository and
retrieved original blocks. No applicability filtering here: every question is
attempted. LLM 2 does NOT compute criticality, validation or risks.
"""
import json

from ..facts import fact_lines, retrieve_blocks
from ..llm import complete_json
from ..util import now_iso, to_int, to_yesno
from .catalogue import APP_FIELDS, CONTROLS, STRUCTURED_FIELDS

SYSTEM = """You are LLM 2 (report question answering) for a bank Information Security Risk Assessment (ISRA).
Answer every QUESTION using only the FACTS repository and the ORIGINAL BLOCKS provided.
Rules:
- Supported answer: typed value + concise evidence-based explanation + fact_ids and/or evidence_block_ids.
- Multiple sources: include all relevant references.
- Contradictory evidence: status "conflict"; put competing values in `alternatives` (each with fact_ids).
- No evidence: status "unknown", answer null. NEVER turn missing information into "No" or "NA".
- Planned / BRD requirements are not implemented controls.
- Do not compute criticality, compliance, findings or severity.
- Use allowed values exactly when `allowed` is given.
Return {"answers":[{"question_id":str,"answer":any,"explanation":str,"fact_ids":[str],"evidence_block_ids":[str],
"status":"answered|unknown|conflict","alternatives":[{"answer":any,"fact_ids":[str]}]}]}
"""

CONTROL_ANSWER_SHAPES = {
    "yesno": '{"value":"Yes|No","detail":str|null}',
    "periods": '{"regular_days":int|null,"admin_days":int|null,"enforced":"Yes|No|null","detail":str|null}',
    "days": '{"value":"Yes|No","days":int|null,"detail":str|null}',
    "crypto": '{"applicable_data_present":"Yes|No|null","protected":"Yes|No|null","method":str|null,"algorithm":str|null,'
              '"key_length":str|null,"evidence_from_production":"Yes|No|null","detail":str|null}',
    "int": '{"value":int,"detail":str|null}',
    "text": '{"value":str,"detail":str|null}',
}


def question_groups():
    g_app = [{"question_id": f["id"], "question": f["q"], "type": f["type"], "allowed": f.get("allowed")} for f in APP_FIELDS]
    s = {x["id"]: x for x in STRUCTURED_FIELDS}

    def sq(fid):
        f = s[fid]
        return {"question_id": fid, "question": f["q"], "type": f["type"], "schema": f.get("item_schema")}

    g_people = [sq("STAKEHOLDERS"), sq("DATA_ELEMENTS"), sq("SERVERS")]
    g_process = [sq("INTRO"), sq("PROCESSES"), sq("TECH_OBS")]
    g_controls = [{"question_id": c["id"], "question": c["q"], "type": "object",
                   "answer_shape": CONTROL_ANSWER_SHAPES[c["type"]]} for c in CONTROLS]
    g_testing = [sq("VA_SUMMARY"), sq("PT_FINDINGS"), sq("HISTORY")]
    return [("application", g_app), ("people_data", g_people), ("processes", g_process),
            ("controls", g_controls), ("testing", g_testing)]


def _validate_factory(qids, fact_ids, block_ids):
    def validate(obj, final=False):
        if not isinstance(obj, dict) or not isinstance(obj.get("answers"), list):
            raise ValueError("must return {'answers': [...]}")
        got = {a.get("question_id") for a in obj["answers"] if isinstance(a, dict)}
        missing = [q for q in qids if q not in got]
        if missing:
            if not final:
                raise ValueError(f"answers missing for {missing[:6]} - answer every question (status unknown if no evidence)")
            # last attempt: never fail the whole stage - an unanswered question is simply unknown
            for q in missing:
                obj["answers"].append({"question_id": q, "status": "unknown",
                                       "explanation": "The model did not return an answer for this question."})
        for a in obj["answers"]:
            if a.get("status") not in ("answered", "unknown", "conflict"):
                if not final:
                    raise ValueError(f"invalid status for {a.get('question_id')}")
                a["status"] = "unknown"
    return validate


def answer_all(state, blocks, on_progress=None):
    facts = state["facts"]
    fact_ids = {f["fact_id"] for f in facts}
    block_map = {b["block_id"]: b for b in blocks}
    flines = fact_lines(facts)
    results, meta = {}, []
    groups = question_groups()
    for gi, (gname, qs) in enumerate(groups):
        if not facts:  # nothing was stated: every question is unknown, no model call (cannot hallucinate)
            for q in qs:
                results[q["question_id"]] = _envelope({"question_id": q["question_id"], "status": "unknown",
                                                       "explanation": "No facts were extracted from the uploaded documents."},
                                                      fact_ids, block_map, facts)
            continue
        retrieved = {}
        for q in qs:
            for b in retrieve_blocks(blocks, q["question"] + " " + q["question_id"], k=3):
                retrieved[b["block_id"]] = b
        user = ("QUESTIONS:\n" + json.dumps(qs, ensure_ascii=False) +
                "\n\nFACTS (fact_id | attribute | entity | value | assertion | env | blocks):\n" + (flines or "(none)") +
                "\n\nORIGINAL BLOCKS:\n" + "\n".join(f"[{b['block_id']}] {b['text']}" for b in retrieved.values()))
        obj, m = complete_json("LLM2_ISRA_ANSWERS_" + gname.upper(), SYSTEM, user,
                               validate=_validate_factory([q["question_id"] for q in qs], fact_ids, block_map))
        meta.append(m)
        for a in obj["answers"]:
            if a.get("question_id") in {q["question_id"] for q in qs}:
                results[a["question_id"]] = _envelope(a, fact_ids, block_map, facts)
        if on_progress:
            on_progress(gi + 1, len(groups))
    return results, meta


def unwrap_answer(v):
    """The model sometimes nests a structured answer one level too deep, as {"value": {...}} or
    {"value": "{\"enforced\": \"No\", ...}"}, or returns the object as a JSON string. Flatten it so that rules,
    UI and export see the real fields (e.g. enforced / regular_days)."""
    if isinstance(v, str):
        t = v.strip()
        if t.startswith("{") and t.endswith("}"):
            try:
                parsed = json.loads(t)
            except ValueError:
                return v
            return unwrap_answer(parsed) if isinstance(parsed, dict) else v
        return v
    if isinstance(v, dict) and "value" in v:
        inner = unwrap_answer(v["value"]) if isinstance(v["value"], (str, dict)) else v["value"]
        if isinstance(inner, dict):
            out = dict(inner)
            for k, x in v.items():
                if k != "value" and (out.get(k) in (None, "") or k not in out):
                    out[k] = x
            return out
        if inner is not v["value"]:
            return dict(v, value=inner)
    return v


def _envelope(a, fact_ids, block_map, facts):
    flags = []
    fids = [f for f in (a.get("fact_ids") or []) if f in fact_ids]
    if len(fids) != len(a.get("fact_ids") or []):
        flags.append("unverified_fact_reference_dropped")
    bids = [b for b in (a.get("evidence_block_ids") or []) if b in block_map]
    if len(bids) != len(a.get("evidence_block_ids") or []):
        flags.append("unverified_block_reference_dropped")
    # resolve blocks from facts (backend resolves citations, never trusts model text)
    fmap = {f["fact_id"]: f for f in facts}
    for fid in fids:
        for e in fmap[fid]["evidence"]:
            for b in e["block_ids"]:
                if b not in bids:
                    bids.append(b)
    status = a.get("status")
    answer = unwrap_answer(a.get("answer"))
    if status == "answered" and not fids and not bids:
        status, flags = "unknown", flags + ["answer_without_evidence_rejected"]
        answer = None
    if status == "unknown":
        answer = None
    alts = []
    for alt in a.get("alternatives") or []:
        alts.append({"answer": unwrap_answer(alt.get("answer")), "fact_ids": [f for f in alt.get("fact_ids") or [] if f in fact_ids]})
    return {
        "question_id": a["question_id"], "ai_value": answer, "value": answer, "status": status,
        "explanation": (a.get("explanation") or "")[:1500], "fact_ids": fids, "evidence_block_ids": bids,
        "alternatives": alts, "flags": flags, "origin": "llm2_extraction", "updated_at": now_iso(), "overridden": False,
    }


# ---------------------------------------------------------------------------
# typed accessors used by rules / export
# ---------------------------------------------------------------------------
def eff(state, qid):
    """Effective (possibly analyst-corrected) value, or None when unknown / conflict."""
    a = state.get("answers", {}).get(qid)
    if not a:
        return None
    if a.get("status") in ("unknown", "conflict") and not a.get("overridden"):
        return None
    return unwrap_answer(a.get("value"))


def eff_enum(state, qid, allowed):
    v = eff(state, qid)
    if v is None:
        return None
    if isinstance(v, dict):
        v = v.get("value")
    s = str(v).strip().lower()
    for a in allowed:
        if s == a.lower():
            return a
    # loose matches
    for a in allowed:
        if a.lower() in s or s in a.lower():
            return a
    return None


def control_value(state, cid):
    """Normalised dict for a control answer: always has 'value' key (or None)."""
    v = eff(state, cid)
    if v is None:
        return None
    if not isinstance(v, dict):
        v = {"value": v}
    out = dict(v)
    if "value" in out and out["value"] is not None and not isinstance(out["value"], int):
        yn = to_yesno(out["value"])
        out["yn"] = yn
    if "protected" in out:
        out["protected_yn"] = to_yesno(out.get("protected"))
        out["applicable_yn"] = to_yesno(out.get("applicable_data_present"))
    for k in ("regular_days", "admin_days", "days"):
        if k in out:
            out[k] = to_int(out[k])
    return out


def users(state):
    v = eff(state, "APP_USERS")
    if v is None:
        return {"internal": None, "external": None, "total": None}
    if isinstance(v, (int, float, str)):
        return {"internal": None, "external": None, "total": to_int(v)}
    return {"internal": to_int(v.get("internal")), "external": to_int(v.get("external")), "total": to_int(v.get("total"))}
