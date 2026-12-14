"""
Stage orchestration (runs inside a background job).

ISRA:  ocr -> extract -> answer -> rules -> assess     ("full" runs all five)
PT:    ocr -> extract (+candidates) | scope | draft     ("prepare" = ocr + extract, "draft_all" = scope + draft)
`ocr` only reads what has not been read yet, so re-running it is cheap.
"""
import logging
import time

from .facts import extract_facts
from .service import ServiceError, audit, load_blocks, load_state, record_stage, save_blocks, save_state
from .storage import assessment_lock
from .util import now_iso


log = logging.getLogger("cisd.jobs")


def run(kind, aid, actor, stage, progress, **kw):
    if kind == "isra":
        steps = {"full": ["ocr", "extract", "answer", "rules", "assess"], "ocr": ["ocr"], "extract": ["extract"], "answer": ["answer"],
                 "rules": ["rules"], "assess": ["assess"], "reassess": ["reassess"]}[stage]
        table = ISRA_STAGES
    else:
        steps = {"prepare": ["ocr", "extract"], "ocr": ["ocr"], "extract": ["extract"], "candidates": ["candidates"], "scope": ["scope"],
                 "draft": ["draft"], "draft_all": ["scope", "draft"]}[stage]
        table = PT_STAGES
    for s in steps:
        progress(f"{s}...")
        t0 = time.time()
        table[s](aid, actor, progress, **kw)
        log.info("Assessment %s: step '%s' done in %.1f s", aid, s, time.time() - t0)


# ---------------------------------------------------------------------------
# shared
# ---------------------------------------------------------------------------
def _protected_fact_ids(st):
    """Facts referenced by reviewed/analyst records keep their ids across re-extraction."""
    ids = set()
    for a in st.get("answers", {}).values():
        if a.get("overridden"):
            ids.update(a.get("fact_ids", []))
    for f in st.get("findings", []):
        if f.get("edited") or f.get("review_status") == "approved":
            ids.update(f.get("fact_ids", []))
    for f in st.get("pt", {}).get("findings", []):
        ids.update(f.get("fact_ids", []))
    for c in st.get("pt", {}).get("candidates", []):
        if c.get("decision") != "pending":
            ids.update(c.get("fact_ids", []))
    return ids


def run_ocr(aid, actor, progress, **kw):
    """Reads uploaded images, scanned PDF pages and embedded images with the multimodal model (see ocr.py).
    One unreadable image never fails the job: failures are recorded and shown, and retried on the next run."""
    from . import ocr
    from .storage import get_store
    st = load_state(aid)
    items, decisions = ocr.plan(st, load_blocks(aid))
    results, pending = ocr.read_items(st, items, get_store(), on_progress=lambda i, n: progress(f"OCR: image {i}/{n}"))
    with assessment_lock(aid):
        st = load_state(aid)
        blocks, summary = ocr.apply(st, load_blocks(aid), results, decisions, pending)
        save_blocks(aid, blocks)
        if summary["new_blocks"]:
            st["stale"]["facts"] = "Text was read from images (OCR) - re-run fact extraction."
        if summary["failed"] or summary["pending"]:
            st["stale"]["ocr"] = (f"{summary['failed']} image(s)/page(s) could not be read by OCR"
                                  + (f" and {summary['pending']} are still waiting" if summary["pending"] else "")
                                  + " - check the vision model on the Diagnostics page, then re-run 'Read images (OCR)'.")
        else:
            st["stale"].pop("ocr", None)
        record_stage(st, "ocr", "done", meta=summary)
        log.info("OCR: %s scanned page(s) and %s image(s) read, %s without text, %s failed, %s pending, %s duplicate(s), "
                 "%s skipped", summary["pages_read"], summary["images_read"], summary["no_text"], summary["failed"],
                 summary["pending"], summary["duplicates"], summary["skipped"])
        audit(st, actor, "run_stage", "ocr", None, {k: summary[k] for k in ("pages_read", "images_read", "no_text", "failed",
                                                                            "skipped", "duplicates", "pending", "new_blocks")})
        save_state(st)


def _extract(aid, actor, progress, kind):
    st = load_state(aid)
    blocks = load_blocks(aid)
    if not any(b["kind"] != "pdf_page_unreadable" for b in blocks):
        live = [d for d in st["documents"] if not d.get("removed")]
        if not live:
            raise ServiceError("No documents: upload documents first.")
        if st.get("assets") or blocks:
            raise ServiceError("Nothing readable yet: the documents contain only images or scanned pages, and OCR has not "
                               "read any text from them. " + (st["stale"].get("ocr") or
                               "Run 'Read images (OCR)' and check its result on the Processing tab."))
        raise ServiceError("No readable content in the uploaded documents (see the Documents tab for parse issues).")
    manual = [dict(f) for f in st["facts"] if str(f.get("origin", "")).startswith("manual") or f["fact_id"] in _protected_fact_ids(st)]
    facts, conflicts, meta = extract_facts(st, blocks, kind, keep=manual,
                                           on_progress=lambda i, n: progress(f"extract: chunk {i}/{n}"))
    with assessment_lock(aid):
        st = load_state(aid)
        st["facts"], st["conflicts"] = facts, conflicts
        st["stale"].pop("facts", None)
        st["stale"]["answers" if kind == "isra" else "candidates"] = "Facts re-extracted - downstream stages should be re-run."
        record_stage(st, "extract", "done", meta={"chunks": len(meta), "facts": len(facts), "conflicts": len(conflicts),
                                                  "llm": meta})
        audit(st, actor, "run_stage", "extract", None, {"facts": len(facts), "conflicts": len(conflicts)})
        save_state(st)


# ---------------------------------------------------------------------------
# ISRA
# ---------------------------------------------------------------------------
def isra_extract(aid, actor, progress, **kw):
    _extract(aid, actor, progress, "isra")


def isra_answer(aid, actor, progress, **kw):
    from .isra.answers import answer_all
    st = load_state(aid)
    if (st["stages"].get("extract") or {}).get("status") != "done":
        raise ServiceError("Run fact extraction first.")
    blocks = load_blocks(aid)
    answers, meta = answer_all(st, blocks, on_progress=lambda i, n: progress(f"answer: group {i}/{n}"))
    with assessment_lock(aid):
        st = load_state(aid)
        for qid, a in answers.items():
            old = st["answers"].get(qid)
            if old and old.get("overridden"):
                old["ai_value_latest"] = a["ai_value"]
                old["ai_status_latest"] = a["status"]
                continue
            st["answers"][qid] = a
        st["stale"].pop("answers", None)
        record_stage(st, "answer", "done", meta={"questions": len(answers), "llm": meta})
        audit(st, actor, "run_stage", "answer", None, {"questions": len(answers)})
        save_state(st)
    isra_rules(aid, actor, progress)


def recompute_isra(st):
    """Deterministic recomputation + dependency invalidation. Returns list of change notes."""
    from .isra.rules import compute_valuation, evaluate_controls
    prev_val = st.get("valuation", {}).get("criticality")
    prev_controls = {k: v["validation"] for k, v in st.get("controls", {}).items()}
    st["valuation"] = compute_valuation(st)
    st["controls"], st["context"] = evaluate_controls(st, st["valuation"])
    notes = []
    if prev_val != st["valuation"].get("criticality") and prev_val is not None:
        notes.append(f"Criticality changed {prev_val} -> {st['valuation'].get('criticality') or 'pending'}")
    changed = {k for k, v in st["controls"].items() if prev_controls.get(k) != v["validation"]}
    for f in st.get("findings", []):
        if f["review_status"] == "rejected":
            continue
        ctl = [q for q in f["related_questions"] if q in st["controls"]]
        bad = [q for q in ctl if st["controls"][q]["validation"] != "Non-Compliant"]
        if bad:
            f["stale"] = True
            f["stale_reason"] = "Basis changed: " + ", ".join(f"{q} is now {st['controls'][q]['validation']}" for q in bad) + \
                                " - reassess (not removed automatically)."
        elif set(ctl) & changed or (notes and f.get("impact")):
            f["stale"] = True
            f["stale_reason"] = "; ".join(notes) or "Related control re-evaluated."
    covered = {q for f in st.get("findings", []) if f["review_status"] != "rejected" for q in f["related_questions"]}
    st["uncovered_controls"] = [k for k, v in st["controls"].items()
                                if v["applicability"] == "applicable" and v["validation"] == "Non-Compliant" and k not in covered]
    if changed:
        notes.append("Control validation changed: " + ", ".join(sorted(changed)))
    return notes


def isra_rules(aid, actor, progress, **kw):
    with assessment_lock(aid):
        st = load_state(aid)
        notes = recompute_isra(st)
        record_stage(st, "rules", "done", meta={"criticality": st["valuation"].get("criticality"), "notes": notes})
        audit(st, actor, "run_stage", "rules", None, {"criticality": st["valuation"].get("criticality")})
        save_state(st)


def isra_assess(aid, actor, progress, only_controls=None, **kw):
    from .isra.risk import integrate_findings, run_risk_assessment
    st = load_state(aid)
    if not st.get("controls"):
        raise ServiceError("Run question answering and rules first.")
    decisions, findings, meta = run_risk_assessment(st, only_controls=only_controls, on_progress=progress)
    with assessment_lock(aid):
        st = load_state(aid)
        st["control_llm"].update(decisions)
        recompute_isra(st)
        integrate_findings(st, findings, only_controls=only_controls)
        recompute_isra(st)
        record_stage(st, "assess", "done", meta={"new_candidates": len(findings), "decisions": len(decisions), "llm": meta,
                                                 "scope": only_controls or "all"})
        audit(st, actor, "run_stage", "assess", None, {"candidates": len(findings), "only": only_controls})
        save_state(st)


def isra_reassess(aid, actor, progress, only_controls=None, **kw):
    st = load_state(aid)
    affected = set(only_controls or [])
    if not affected:
        for f in st.get("findings", []):
            if f.get("stale"):
                affected.update(q for q in f["related_questions"] if q in st["controls"])
        affected.update(st.get("uncovered_controls", []))
    if not affected:
        return
    isra_assess(aid, actor, progress, only_controls=sorted(affected))


ISRA_STAGES = {"ocr": run_ocr, "extract": isra_extract, "answer": isra_answer, "rules": isra_rules, "assess": isra_assess,
               "reassess": isra_reassess}


# ---------------------------------------------------------------------------
# PT
# ---------------------------------------------------------------------------
def pt_extract(aid, actor, progress, **kw):
    _extract(aid, actor, progress, "pt")
    pt_candidates(aid, actor, progress)


def pt_candidates(aid, actor, progress, **kw):
    from .pt.pipeline import build_candidates
    with assessment_lock(aid):
        st = load_state(aid)
        cands = build_candidates(st)
        st["stale"].pop("candidates", None)
        record_stage(st, "candidates", "done", meta={"candidates": len(cands)})
        audit(st, actor, "run_stage", "candidates", None, {"candidates": len(cands)})
        save_state(st)


def pt_scope(aid, actor, progress, **kw):
    from .pt.pipeline import answer_scope
    st = load_state(aid)
    blocks = load_blocks(aid)
    scope, tools, meta = answer_scope(st, blocks)
    with assessment_lock(aid):
        st = load_state(aid)
        for k, v in scope.items():
            old = st["pt"]["scope"].get(k)
            if old and old.get("overridden"):
                old["ai_value_latest"] = v["ai_value"]
                continue
            st["pt"]["scope"][k] = v
        manual_tools = [t for t in st["pt"].get("tools", []) if t.get("status") in ("confirmed", "manual")]
        names = {t["name"].lower() for t in manual_tools if t.get("name")}
        st["pt"]["tools"] = manual_tools + [t for t in tools if (t.get("name") or "").lower() not in names]
        record_stage(st, "scope", "done", meta={"llm": meta})
        audit(st, actor, "run_stage", "scope", None, {"fields": len(scope), "tools": len(tools)})
        save_state(st)


def pt_draft(aid, actor, progress, finding_ids=None, **kw):
    from .pt.pipeline import draft_finding, report_findings, summary
    st = load_state(aid)
    blocks = load_blocks(aid)
    targets = [f for f in report_findings(st) if (not finding_ids or f["finding_id"] in finding_ids)
               and f["review_status"] != "approved"]
    metas = []
    for i, f in enumerate(targets):
        progress(f"draft: finding {i + 1}/{len(targets)}")
        metas.append(draft_finding(st, f, blocks))
    with assessment_lock(aid):
        fresh = load_state(aid)
        drafted = {f["finding_id"]: f for f in targets}
        # edits are blocked while a job runs, so drafted copies can replace stored ones
        fresh["pt"]["findings"] = [drafted.get(f["finding_id"], f) for f in fresh["pt"]["findings"]]
        fresh["pt"]["summary"] = summary(fresh)
        record_stage(fresh, "draft", "done", meta={"findings": len(targets), "llm": metas})
        audit(fresh, actor, "run_stage", "draft", None, {"findings": [f["finding_id"] for f in targets]})
        save_state(fresh)


PT_STAGES = {"ocr": run_ocr, "extract": pt_extract, "candidates": pt_candidates, "scope": pt_scope, "draft": pt_draft}


def stamp():
    return now_iso()
