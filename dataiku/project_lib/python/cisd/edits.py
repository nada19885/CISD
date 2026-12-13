"""
Analyst / tester edits with audit trail and dependency propagation.

Editable with audit : answers, control decisions, narrative content, findings
                      (text, Impact/Likelihood, New/Existing, status), residual
                      risks, PT scope/findings/ratings/tools, metadata.
Derived / protected : asset value, criticality, severity (ISRA), counts,
                      summaries - always recomputed, never typed in.
"""
import copy

from .config import ISRA_RISK_AREAS, OWASP_2021, PT_IMPACTS, PT_LIKELIHOODS, PT_SEVERITIES
from .pipelines import recompute_isra
from .service import ServiceError, _guard_idle, audit, load_state, save_state
from .storage import assessment_lock
from .util import now_iso, seq_id


def _need_reason(reason):
    """A reason is optional (recorded in the audit trail when given). Kept as a hook so a rule can be re-enabled
    for production by raising ServiceError here."""
    return None


# ===========================================================================
# ISRA
# ===========================================================================
def edit_answer(aid, actor, qid, value, reason, evidence_note=None, status="answered"):
    _guard_idle(aid)
    _need_reason(reason)
    with assessment_lock(aid):
        st = load_state(aid, actor)
        a = st["answers"].get(qid) or {"question_id": qid, "ai_value": None, "fact_ids": [], "evidence_block_ids": [],
                                      "explanation": "", "alternatives": [], "flags": [], "origin": "analyst"}
        old = {"value": a.get("value"), "status": a.get("status")}
        a.setdefault("history", []).append({"at": now_iso(), "actor": actor, "old": old, "reason": reason,
                                            "evidence": evidence_note})
        a.update({"value": value, "status": status, "overridden": True, "override_by": actor, "override_at": now_iso(),
                  "override_reason": reason, "override_evidence": evidence_note})
        st["answers"][qid] = a
        notes = recompute_isra(st)
        audit(st, actor, "edit_answer", qid, old, {"value": value, "status": status}, reason, evidence_note)
        st["last_change_notes"] = notes
        return save_state(st)


def revert_answer(aid, actor, qid, reason):
    _need_reason(reason)
    with assessment_lock(aid):
        st = load_state(aid, actor)
        a = st["answers"].get(qid)
        if not a or not a.get("overridden"):
            raise ServiceError("Answer has no analyst override.")
        old = a.get("value")
        a["value"] = a.get("ai_value_latest", a.get("ai_value"))
        a["status"] = a.get("ai_status_latest") or ("answered" if a["value"] is not None else "unknown")
        a["overridden"] = False
        a.setdefault("history", []).append({"at": now_iso(), "actor": actor, "old": {"value": old}, "reason": "revert" + (": " + reason if reason else "")})
        st["last_change_notes"] = recompute_isra(st)
        audit(st, actor, "revert_answer", qid, old, a["value"], reason)
        return save_state(st)


def set_control_decision(aid, actor, cid, validation, reason):
    """Analyst confirms/overrides a control validation (Compliant / Non-Compliant / NA) or clears it (None)."""
    _need_reason(reason)
    if validation not in (None, "Compliant", "Non-Compliant", "NA"):
        raise ServiceError("validation must be Compliant, Non-Compliant, NA or empty")
    with assessment_lock(aid):
        st = load_state(aid, actor)
        old = st["control_overrides"].get(cid)
        if validation is None:
            st["control_overrides"].pop(cid, None)
        else:
            st["control_overrides"][cid] = {"validation": validation, "reason": reason, "actor": actor, "at": now_iso()}
        st["last_change_notes"] = recompute_isra(st)
        audit(st, actor, "control_decision", cid, old, validation, reason)
        return save_state(st)


FINDING_EDITABLE = {"title", "description", "risk_area", "impact_statement", "impact", "impact_reason", "likelihood",
                    "likelihood_reason", "recommendation", "new_existing", "existing_ref", "workflow_status",
                    "related_questions"}


def edit_finding(aid, actor, fid, changes, reason):
    from .isra.risk import recompute_finding
    _guard_idle(aid)
    _need_reason(reason)
    bad = set(changes) - FINDING_EDITABLE
    if bad:
        raise ServiceError(f"Fields not editable: {sorted(bad)} (severity is calculated)")
    if "risk_area" in changes and changes["risk_area"] not in ISRA_RISK_AREAS:
        raise ServiceError("Unknown risk area")
    for k in ("impact", "likelihood"):
        if k in changes and changes[k] not in (None, ""):
            try:
                changes[k] = int(changes[k])
            except ValueError:
                raise ServiceError(f"{k} must be 1-5")
            if not 1 <= changes[k] <= 5:
                raise ServiceError(f"{k} must be 1-5")
        elif k in changes:
            changes[k] = None
    if changes.get("new_existing") not in (None, "", "New", "Existing"):
        raise ServiceError("new_existing must be New or Existing")
    with assessment_lock(aid):
        st = load_state(aid, actor)
        f = next((x for x in st["findings"] if x["finding_id"] == fid), None)
        if not f:
            raise ServiceError("Finding not found", 404)
        old = {k: copy.deepcopy(f.get(k)) for k in changes}
        f.update(changes)
        f["edited"] = True
        f["history"].append({"at": now_iso(), "actor": actor, "old": old, "new": changes, "reason": reason})
        if f["review_status"] == "approved":
            f["review_status"] = "pending_review"  # renewed review after change
        if "related_questions" in changes or "impact" in changes or "likelihood" in changes:
            f["stale"] = False
            f["stale_reason"] = None
        recompute_finding(f)
        recompute_isra(st)
        audit(st, actor, "edit_finding", fid, old, changes, reason)
        return save_state(st)


def review_finding(aid, actor, fid, decision, reason):
    _need_reason(reason)
    if decision not in ("approved", "rejected", "pending_review"):
        raise ServiceError("decision must be approved, rejected or pending_review")
    with assessment_lock(aid):
        st = load_state(aid, actor)
        f = next((x for x in st["findings"] if x["finding_id"] == fid), None)
        if not f:
            raise ServiceError("Finding not found", 404)
        if decision == "approved":
            missing = [k for k in ("title", "description", "impact_statement", "recommendation", "risk_area") if not f.get(k)]
            if f.get("impact") is None or f.get("likelihood") is None:
                missing.append("impact/likelihood")
            if f.get("stale"):
                missing.append("stale basis must be reassessed")
            if missing:
                raise ServiceError("Cannot approve - missing: " + ", ".join(missing))
        old = f["review_status"]
        f["review_status"] = decision
        f["reviewed_by"], f["reviewed_at"], f["review_reason"] = actor, now_iso(), reason
        f["history"].append({"at": now_iso(), "actor": actor, "old": {"review_status": old},
                             "new": {"review_status": decision}, "reason": reason})
        recompute_isra(st)
        audit(st, actor, "review_finding", fid, old, decision, reason)
        return save_state(st)


def add_finding(aid, actor, data, reason):
    from .isra.risk import _finding_from
    _need_reason(reason)
    if not data.get("related_questions"):
        raise ServiceError("Link the finding to at least one control, observation or testing item.")
    if not data.get("evidence_note"):
        raise ServiceError("An analyst finding requires an evidence note.")
    with assessment_lock(aid):
        st = load_state(aid, actor)
        f = _finding_from(data, {x["fact_id"] for x in st["facts"]}, "analyst")
        f["finding_id"] = seq_id("R", [x["finding_id"] for x in st["findings"] + st.get("superseded_findings", [])])
        f["evidence_note"] = data["evidence_note"]
        f["edited"] = True
        st["findings"].append(f)
        recompute_isra(st)
        audit(st, actor, "add_finding", f["finding_id"], None, data, reason)
        return save_state(st)


def upsert_residual(aid, actor, data, reason):
    from .isra.rules import rating_label, severity
    _need_reason(reason)
    with assessment_lock(aid):
        st = load_state(aid, actor)
        fids = {f["finding_id"] for f in st["findings"]}
        if data.get("finding_id") not in fids:
            raise ServiceError("Residual risk must reference an original finding.")
        if not data.get("mitigation") or not data.get("verification_evidence"):
            raise ServiceError("Residual risk requires implemented mitigation and verification evidence.")
        rr = st.setdefault("residual_risks", [])
        cur = next((x for x in rr if x["residual_id"] == data.get("residual_id")), None)
        rec = {k: data.get(k) for k in ("finding_id", "title", "description", "risk_area", "impact_statement", "impact",
                                         "likelihood", "recommendation", "mitigation", "verification_evidence", "comment")}
        for k in ("impact", "likelihood"):
            rec[k] = int(rec[k]) if rec.get(k) not in (None, "") else None
        rec["severity"], rec["score"] = severity(rec["impact"], rec["likelihood"])
        rec["impact_label"] = rating_label("impact", rec["impact"]) if rec["impact"] else None
        rec["likelihood_label"] = rating_label("likelihood", rec["likelihood"]) if rec["likelihood"] else None
        if cur:
            old = copy.deepcopy(cur)
            cur.update(rec)
            audit(st, actor, "edit_residual", cur["residual_id"], old, rec, reason)
        else:
            rec["residual_id"] = seq_id("RR", [x["residual_id"] for x in rr])
            rec["created_by"], rec["created_at"] = actor, now_iso()
            rr.append(rec)
            audit(st, actor, "add_residual", rec["residual_id"], None, rec, reason)
        return save_state(st)


def delete_residual(aid, actor, rid, reason):
    _need_reason(reason)
    with assessment_lock(aid):
        st = load_state(aid, actor)
        before = st.get("residual_risks", [])
        st["residual_risks"] = [x for x in before if x["residual_id"] != rid]
        audit(st, actor, "delete_residual", rid, None, None, reason)
        return save_state(st)


# ===========================================================================
# PT
# ===========================================================================
def _pt_refresh(st):
    from .pt.pipeline import summary
    st["pt"]["summary"] = summary(st)


def pt_confirm(aid, actor, cid, note, scope_note=None):
    from .pt.pipeline import confirm_candidate
    _guard_idle(aid)
    with assessment_lock(aid):
        st = load_state(aid, actor)
        try:
            f = confirm_candidate(st, cid, actor, note, scope_note)
        except (ValueError, StopIteration) as e:
            raise ServiceError(str(e) or "Candidate not found")
        _pt_refresh(st)
        audit(st, actor, "confirm_finding", cid, None, {"finding_id": f["finding_id"]}, note)
        return save_state(st)


def pt_reject(aid, actor, cid, reason):
    from .pt.pipeline import reject_candidate
    _need_reason(reason)
    with assessment_lock(aid):
        st = load_state(aid, actor)
        try:
            reject_candidate(st, cid, actor, reason)
        except (ValueError, StopIteration) as e:
            raise ServiceError(str(e) or "Candidate not found")
        audit(st, actor, "reject_candidate", cid, None, None, reason)
        return save_state(st)


def pt_manual_candidate(aid, actor, name, observation, ratings):
    from .pt.pipeline import add_manual_candidate
    if not name or not observation:
        raise ServiceError("Name and the actual observation are required.")
    with assessment_lock(aid):
        st = load_state(aid, actor)
        c = add_manual_candidate(st, name.strip(), observation.strip(), ratings, actor)
        audit(st, actor, "manual_candidate", c["candidate_id"], None, {"name": name, "observation": observation, "ratings": ratings})
        return save_state(st)


def pt_edit_scope(aid, actor, field, value, reason):
    _need_reason(reason)
    with assessment_lock(aid):
        st = load_state(aid, actor)
        cur = st["pt"]["scope"].get(field) or {"ai_value": None, "fact_ids": [], "reason": ""}
        old = cur.get("value")
        cur.setdefault("history", []).append({"at": now_iso(), "actor": actor, "old": old, "reason": reason})
        cur.update({"value": value, "status": "supported", "overridden": True, "origin": "tester",
                    "override_by": actor, "override_reason": reason})
        st["pt"]["scope"][field] = cur
        audit(st, actor, "edit_scope", field, old, value, reason)
        return save_state(st)


PT_TEXT_FIELDS = {"description", "impact_statement", "recommendation", "owasp"}


def pt_edit_finding(aid, actor, fid, changes, reason):
    _guard_idle(aid)
    _need_reason(reason)
    with assessment_lock(aid):
        st = load_state(aid, actor)
        f = next((x for x in st["pt"]["findings"] if x["finding_id"] == fid), None)
        if not f:
            raise ServiceError("Finding not found", 404)
        old = {}
        for k, v in changes.items():
            if k == "name":
                old[k] = f["name"]
                f["name"] = v.strip()
                f["stale"] = True
                f["stale_reason"] = "Renamed - re-run catalogue match/drafting if needed."
            elif k in PT_TEXT_FIELDS:
                if k == "owasp" and v and v not in OWASP_2021:
                    raise ServiceError("OWASP code must be A01..A10")
                old[k] = copy.deepcopy(f["fields"].get(k))
                fld = f["fields"].setdefault(k, {})
                fld.update({"value": v, "origin": "analyst", "status": "reviewed", "edited_by": actor, "edited_at": now_iso()})
            elif k in ("severity", "impact", "likelihood"):
                allowed = {"severity": PT_SEVERITIES, "impact": PT_IMPACTS, "likelihood": PT_LIKELIHOODS}[k]
                if v not in allowed and v not in (None, ""):
                    raise ServiceError(f"{k} must be one of {allowed}")
                old[k] = copy.deepcopy(f["ratings"][k])
                f["ratings"][k] = {"value": v or None, "source": "analyst" if v else None,
                                   "status": "reviewed" if v else "pending", "reason": reason, "fact_ids": []}
                if k in ("impact", "likelihood") and f["ratings"]["severity"]["value"]:
                    f["rating_flags"] = [f"{k.title()} changed - reassess Severity (not auto-changed)."]
            elif k == "risk_area":
                old[k] = copy.deepcopy(f["risk_area"])
                f["risk_area"] = {"value": v, "source": "analyst", "status": "reviewed"}
            elif k == "new_existing":
                if v not in (None, "", "New", "Existing"):
                    raise ServiceError("New/Existing must be New or Existing")
                old[k] = copy.deepcopy(f["new_existing"])
                f["new_existing"].update({"value": v or None, "source": "tester", "ref": changes.get("existing_ref")})
            elif k == "existing_ref":
                continue
            else:
                raise ServiceError(f"Field '{k}' not editable")
        if f["review_status"] == "approved":
            f["review_status"] = "draft"
        f["history"].append({"at": now_iso(), "actor": actor, "old": old, "new": changes, "reason": reason})
        _pt_refresh(st)
        audit(st, actor, "edit_pt_finding", fid, old, changes, reason)
        return save_state(st)


def pt_review_finding(aid, actor, fid, decision, reason):
    _need_reason(reason)
    with assessment_lock(aid):
        st = load_state(aid, actor)
        f = next((x for x in st["pt"]["findings"] if x["finding_id"] == fid), None)
        if not f:
            raise ServiceError("Finding not found", 404)
        if decision == "approved":
            missing = [k for k in ("description", "impact_statement", "recommendation") if not (f["fields"].get(k) or {}).get("value")]
            missing += [k for k in ("severity", "impact", "likelihood") if not f["ratings"][k]["value"]]
            if not f["risk_area"].get("value"):
                missing.append("risk_area")
            if not f["new_existing"].get("value"):
                missing.append("new/existing")
            if not (f["fields"].get("owasp") or {}).get("value"):
                missing.append("owasp")
            if missing:
                raise ServiceError("Cannot approve - unresolved: " + ", ".join(missing))
        elif decision not in ("draft",):
            raise ServiceError("decision must be approved or draft")
        old = f["review_status"]
        f["review_status"] = decision
        f["reviewed_by"], f["reviewed_at"] = actor, now_iso()
        if decision == "approved":
            # an AI-proposed rating only reaches the report through this explicit tester approval
            for k in ("severity", "impact", "likelihood"):
                r = f["ratings"][k]
                if r.get("source") == "llm2_proposal":
                    r.update({"status": "accepted", "accepted_by": actor, "accepted_at": now_iso()})
        audit(st, actor, "review_pt_finding", fid, old, decision, reason)
        return save_state(st)


def pt_remove_finding(aid, actor, fid, reason, restore=False):
    _need_reason(reason)
    with assessment_lock(aid):
        st = load_state(aid, actor)
        f = next((x for x in st["pt"]["findings"] if x["finding_id"] == fid), None)
        if not f:
            raise ServiceError("Finding not found", 404)
        f["removed"] = not restore
        f["history"].append({"at": now_iso(), "actor": actor, "old": None, "new": {"removed": not restore}, "reason": reason})
        _pt_refresh(st)
        audit(st, actor, "restore_pt_finding" if restore else "remove_pt_finding", fid, None, None, reason)
        return save_state(st)


def pt_reorder(aid, actor, order):
    with assessment_lock(aid):
        st = load_state(aid, actor)
        pos = {fid: i + 1 for i, fid in enumerate(order)}
        for f in st["pt"]["findings"]:
            f["order"] = pos.get(f["finding_id"], len(pos) + f.get("order", 0))
        _pt_refresh(st)
        audit(st, actor, "reorder_pt_findings", None, None, order)
        return save_state(st)


def pt_set_tools(aid, actor, tools, reason):
    _need_reason(reason)
    with assessment_lock(aid):
        st = load_state(aid, actor)
        old = copy.deepcopy(st["pt"].get("tools", []))
        clean = []
        for t in tools:
            if not t.get("name"):
                continue
            clean.append({"name": t["name"], "version": t.get("version"), "description": t.get("description", ""),
                          "fact_ids": t.get("fact_ids", []), "status": t.get("status") or "confirmed"})
        st["pt"]["tools"] = clean
        audit(st, actor, "set_tools", None, old, clean, reason)
        return save_state(st)


def pt_propose_catalogue(aid, actor, fid, reason):
    """Store generalised guidance from a reviewed finding as a catalogue PROPOSAL (separate approval)."""
    from .pt.pipeline import load_catalogue
    from .storage import get_store
    with assessment_lock(aid):
        st = load_state(aid, actor)
        f = next((x for x in st["pt"]["findings"] if x["finding_id"] == fid), None)
        if not f:
            raise ServiceError("Finding not found", 404)
    cat = load_catalogue()
    prop = {"proposal_id": seq_id("CP", [p["proposal_id"] for p in cat["proposals"]]), "name": f["name"],
            "owasp": (f["fields"].get("owasp") or {}).get("value"), "risk_area": f["risk_area"].get("value"),
            "recommendation_guidance": (f["fields"].get("recommendation") or {}).get("value"),
            "impact_guidance": (f["fields"].get("impact_statement") or {}).get("value"),
            "state": "proposed", "proposed_by": actor, "at": now_iso(), "reason": reason,
            "note": "Reviewer must remove application-specific facts, targets and ratings before approval."}
    cat["proposals"].append(prop)
    get_store().write_json("catalogue/pt_catalogue.json", cat)
    return prop


def approve_catalogue_proposal(actor, proposal_id, edited_entry, reason):
    from .pt.pipeline import load_catalogue
    from .storage import get_store
    _need_reason(reason)
    cat = load_catalogue()
    p = next((x for x in cat["proposals"] if x["proposal_id"] == proposal_id), None)
    if not p:
        raise ServiceError("Proposal not found", 404)
    entry = dict(edited_entry)
    entry.setdefault("id", seq_id("VC", [e["id"] for e in cat["entries"]]))
    entry["version"] = entry.get("version", "1.0")
    entry["approval"] = "approved"
    entry["approved_by"], entry["approved_at"] = actor, now_iso()
    cat["entries"] = [e for e in cat["entries"] if e["id"] != entry["id"]] + [entry]
    p["state"] = "approved"
    p["approved_entry"] = entry["id"]
    get_store().write_json("catalogue/pt_catalogue.json", cat)
    return entry
