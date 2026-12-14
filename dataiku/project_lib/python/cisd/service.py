"""
Workbench service: the single entry point used by the Dataiku webapp backend.

The structured assessment (state.json) is the single source of truth; Word
reports are views generated from a frozen revision of it.
"""
import copy
import io
import logging
import os
import threading
import time
import traceback
import uuid

from . import ingest
from .config import ISRA_DOC_ROLES, PT_DOC_ROLES, RULESET_VERSION, SETTINGS
from .storage import assessment_lock, find_template, get_store
from .util import new_id, next_block_number, now_iso, seq_id, sha256

log = logging.getLogger("cisd.jobs")

ADMIN_USERS = set()  # optionally fill with Dataiku logins allowed to see every assessment

_JOBS = {}
_JOBS_LOCK = threading.Lock()


class ServiceError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


# ---------------------------------------------------------------------------
# persistence helpers
# ---------------------------------------------------------------------------
def _p(aid, *parts):
    return "/".join(["assessments", aid] + list(parts))


def load_state(aid, actor=None):
    st = get_store().read_json(_p(aid, "state.json"))
    if st is None:
        raise ServiceError("Assessment not found", 404)
    if actor is not None:
        check_access(st, actor)
    return st


def save_state(st):
    st["revision"] = st.get("revision", 0) + 1
    st["updated_at"] = now_iso()
    get_store().write_json(_p(st["assessment_id"], "state.json"), st)
    return st


def load_blocks(aid):
    return get_store().read_json(_p(aid, "content.json"), default={"blocks": []})["blocks"]


def save_blocks(aid, blocks):
    get_store().write_json(_p(aid, "content.json"), {"blocks": blocks})


def audit(st, actor, action, target=None, old=None, new=None, reason=None, evidence=None):
    ev = {"event_id": new_id("EV"), "at": now_iso(), "actor": actor, "revision": st.get("revision", 0) + 1,
          "action": action, "target": target, "old": old, "new": new, "reason": reason, "evidence": evidence}
    get_store().append_line(_p(st["assessment_id"], "audit.jsonl"), ev)
    return ev


def check_access(st, actor):
    acc = st.get("access", {})
    if SETTINGS.get("open_access"):
        return True
    if actor in ADMIN_USERS or actor == acc.get("owner") or actor in acc.get("members", []):
        return True
    raise ServiceError("You are not authorised for this assessment", 403)


def _busy(aid):
    with _JOBS_LOCK:
        return any(j["aid"] == aid and j["status"] == "running" for j in _JOBS.values())


def _guard_idle(aid):
    if _busy(aid):
        raise ServiceError("A processing job is running for this assessment; wait for it to finish.", 409)


# ---------------------------------------------------------------------------
# assessments
# ---------------------------------------------------------------------------
def list_assessments(actor):
    store = get_store()
    out = []
    for path in store.list("assessments/"):
        if not path.endswith("/state.json"):
            continue
        st = store.read_json(path)
        try:
            check_access(st, actor)
        except ServiceError:
            continue
        out.append({"assessment_id": st["assessment_id"], "type": st["type"], "name": st["name"],
                    "status": st.get("status"), "updated_at": st.get("updated_at"), "revision": st.get("revision"),
                    "owner": st["access"]["owner"]})
    return sorted(out, key=lambda x: x.get("updated_at") or "", reverse=True)


def create_assessment(kind, name, actor, members=None):
    if kind not in ("isra", "pt"):
        raise ServiceError("type must be isra or pt")
    aid = new_id("A")
    st = {"assessment_id": aid, "type": kind, "name": name.strip() or "Untitled", "status": "draft",
          "created_at": now_iso(), "created_by": actor, "revision": 0, "ruleset": RULESET_VERSION,
          "access": {"owner": actor, "members": list(members or [])},
          "documents": [], "assets": [], "facts": [], "conflicts": [], "stages": {}, "stale": {},
          "metadata": {"report_date": None, "doc_reference": None, "doc_history": [], "review_history": [],
                       "signoffs": {}, "qa": {}, "test_completed": None}}
    if kind == "isra":
        st.update({"answers": {}, "valuation": {}, "controls": {}, "control_llm": {}, "control_overrides": {},
                   "findings": [], "superseded_findings": [], "residual_risks": []})
    else:
        st["pt"] = {"candidates": [], "findings": [], "scope": {}, "tools": []}
    save_state(st)
    audit(st, actor, "create_assessment", aid, None, {"type": kind, "name": name})
    return st


def update_access(aid, actor, members):
    with assessment_lock(aid):
        st = load_state(aid, actor)
        if not SETTINGS.get("open_access") and actor != st["access"]["owner"] and actor not in ADMIN_USERS:
            raise ServiceError("Only the owner can change access", 403)
        old = list(st["access"]["members"])
        st["access"]["members"] = [m.strip() for m in members if m.strip()]
        audit(st, actor, "update_access", aid, old, st["access"]["members"])
        return save_state(st)


# ---------------------------------------------------------------------------
# documents
# ---------------------------------------------------------------------------
def add_document(aid, actor, filename, data, role):
    _guard_idle(aid)
    filename = os.path.basename(filename).replace("\\", "_")
    with assessment_lock(aid):
        st = load_state(aid, actor)
        roles = ISRA_DOC_ROLES if st["type"] == "isra" else PT_DOC_ROLES
        if role not in roles:
            raise ServiceError(f"Unknown document role '{role}'")
        digest = sha256(data)
        if any(d["sha256"] == digest for d in st["documents"]):
            raise ServiceError("This exact file is already uploaded to the assessment.")
        doc_id = seq_id("D", [d["document_id"] for d in st["documents"]])
        store = get_store()
        store.write_bytes(_p(aid, "docs", doc_id, filename), data)
        rec = {"document_id": doc_id, "filename": filename, "role": role, "sha256": digest, "size": len(data),
               "path": _p(aid, "docs", doc_id, filename), "uploaded_by": actor, "uploaded_at": now_iso(),
               "parse_status": "pending", "issues": [], "block_count": 0, "asset_ids": []}
        try:
            blocks, assets, issues = ingest.parse_document(filename, data, doc_id)
            rec["parse_status"] = "readable"
            if any(b["kind"] == "pdf_page_unreadable" for b in blocks) or (not blocks and assets):
                rec["parse_status"] = "partially_readable" if blocks else "image_review_pending"
        except ingest.IngestError as e:
            blocks, assets, issues = [], [], [str(e)]
            rec["parse_status"] = "unreadable"
        all_blocks = load_blocks(aid)
        n0 = next_block_number(all_blocks)
        for i, b in enumerate(blocks):
            b["block_id"] = f"B{n0 + i:04d}"
            b["role"] = role
        all_blocks.extend(blocks)
        save_blocks(aid, all_blocks)
        for a in assets:
            asset_id = seq_id("IMG", [x["asset_id"] for x in st["assets"]])
            path = _p(aid, "assets", asset_id + a["ext"])
            store.write_bytes(path, a["data"])
            st["assets"].append({"asset_id": asset_id, "document_id": doc_id, "path": path, "ext": a["ext"],
                                 "anchor": a["anchor"], "status": a["status"], "purpose": None, "finding_id": None,
                                 "caption": None, "sha256": sha256(a["data"])})
            rec["asset_ids"].append(asset_id)
        rec["issues"] = issues[:200]
        rec["block_count"] = len(blocks)
        st["documents"].append(rec)
        st["stale"]["facts"] = "New document uploaded - re-run extraction."
        audit(st, actor, "upload_document", doc_id, None, {"filename": filename, "role": role, "sha256": digest,
                                                          "parse_status": rec["parse_status"]})
        return save_state(st)


def set_document_role(aid, actor, doc_id, role):
    with assessment_lock(aid):
        st = load_state(aid, actor)
        d = next((x for x in st["documents"] if x["document_id"] == doc_id), None)
        if not d:
            raise ServiceError("Document not found", 404)
        old = d["role"]
        d["role"] = role
        blocks = load_blocks(aid)
        for b in blocks:
            if b["document_id"] == doc_id:
                b["role"] = role
        save_blocks(aid, blocks)
        for f in st["facts"]:
            if any(doc_id in e.get("document_ids", []) for e in f["evidence"]):
                f["roles"] = sorted(set(r for r in f.get("roles", []) if r != old) | {role})
        st["stale"]["facts"] = "Document role changed - re-run extraction/candidates."
        audit(st, actor, "set_document_role", doc_id, old, role)
        return save_state(st)


def remove_document(aid, actor, doc_id, reason):
    _guard_idle(aid)
    with assessment_lock(aid):
        st = load_state(aid, actor)
        d = next((x for x in st["documents"] if x["document_id"] == doc_id), None)
        if not d:
            raise ServiceError("Document not found", 404)
        d["removed"] = True
        d["removed_reason"] = reason
        blocks = [b for b in load_blocks(aid) if b["document_id"] != doc_id]
        save_blocks(aid, blocks)
        st["stale"]["facts"] = "Document removed - re-run extraction."
        audit(st, actor, "remove_document", doc_id, d["filename"], None, reason)
        return save_state(st)


def get_original(aid, actor, doc_id):
    st = load_state(aid, actor)
    d = next((x for x in st["documents"] if x["document_id"] == doc_id), None)
    if not d:
        raise ServiceError("Document not found", 404)
    return d["filename"], get_store().read_bytes(d["path"])


def get_asset(aid, actor, asset_id):
    st = load_state(aid, actor)
    a = next((x for x in st["assets"] if x["asset_id"] == asset_id), None)
    if not a:
        raise ServiceError("Asset not found", 404)
    return a, get_store().read_bytes(a["path"])


def evidence_view(aid, actor, block_ids=None, fact_ids=None):
    """Resolves references for the evidence panel (never trusts model citations)."""
    st = load_state(aid, actor)
    blocks = {b["block_id"]: b for b in load_blocks(aid)}
    docs = {d["document_id"]: d for d in st["documents"]}
    facts = {f["fact_id"]: f for f in st["facts"]}
    bids = list(block_ids or [])
    out_facts = []
    for fid in fact_ids or []:
        f = facts.get(fid)
        if not f:
            continue
        out_facts.append(f)
        for e in f["evidence"]:
            for b in e["block_ids"]:
                if b not in bids:
                    bids.append(b)
    out_blocks = []
    for bid in bids:
        b = blocks.get(bid)
        if not b:
            continue
        d = docs.get(b["document_id"], {})
        out_blocks.append({"block_id": bid, "document_id": b["document_id"], "filename": d.get("filename"),
                           "role": d.get("role"), "locator": b["locator"], "text": b["text"], "kind": b["kind"]})
    return {"facts": out_facts, "blocks": out_blocks}


def document_blocks(aid, actor, doc_id):
    load_state(aid, actor)
    return [b for b in load_blocks(aid) if b["document_id"] == doc_id]


# ---------------------------------------------------------------------------
# jobs
# ---------------------------------------------------------------------------
def start_job(aid, actor, stage, **kwargs):
    st = load_state(aid, actor)
    _guard_idle(aid)
    jid = uuid.uuid4().hex[:12]
    job = {"job_id": jid, "aid": aid, "stage": stage, "status": "running", "progress": "", "error": None,
           "started_at": now_iso(), "finished_at": None, "actor": actor}
    with _JOBS_LOCK:
        _JOBS[jid] = job

    def progress(msg):
        job["progress"] = msg

    def run():
        t0 = time.time()
        log.info("Job %s started: assessment %s, stage '%s'", jid, aid, stage)
        try:
            from . import pipelines
            pipelines.run(st["type"], aid, actor, stage, progress, **kwargs)
            job["status"] = "done"
            log.info("Job %s finished: stage '%s' in %.1f s", jid, stage, time.time() - t0)
        except Exception as e:  # noqa: BLE001
            job["status"] = "failed"
            job["error"] = str(e)
            job["trace"] = traceback.format_exc()[-3000:]
            # the reason and stack only; document content is never part of these messages
            log.error("Job %s FAILED: stage '%s' after %.1f s: %s\n%s", jid, stage, time.time() - t0,
                      str(e)[:500], job["trace"])
        finally:
            job["finished_at"] = now_iso()

    threading.Thread(target=run, daemon=True).start()
    return job


def job_status(jid):
    with _JOBS_LOCK:
        j = _JOBS.get(jid)
    if not j:
        raise ServiceError("Job not found", 404)
    out = {k: v for k, v in j.items() if k != "trace"}
    if j["status"] == "failed":
        out["trace"] = j.get("trace")
    return out


def running_job(aid):
    with _JOBS_LOCK:
        for j in _JOBS.values():
            if j["aid"] == aid and j["status"] == "running":
                return dict(j)
    return None


def record_stage(st, stage, status, meta=None, error=None):
    st["stages"][stage] = {"status": status, "at": now_iso(), "meta": meta, "error": error}


# ---------------------------------------------------------------------------
# metadata (shared)
# ---------------------------------------------------------------------------
META_KEYS = {"report_date", "doc_reference", "doc_history", "review_history", "signoffs", "qa", "test_completed",
             "report_title_short"}


def update_metadata(aid, actor, changes, reason=None):
    _guard_idle(aid)
    with assessment_lock(aid):
        st = load_state(aid, actor)
        for k, v in changes.items():
            if k not in META_KEYS:
                raise ServiceError(f"Metadata key '{k}' is not editable")
            old = copy.deepcopy(st["metadata"].get(k))
            if k == "signoffs":
                for role, so in (v or {}).items():
                    if so.get("signoff") and so.get("signoff") != (old or {}).get(role, {}).get("signoff"):
                        so["recorded_by"], so["recorded_at"] = actor, now_iso()
            if k == "qa":
                for item, q in (v or {}).items():
                    q["reviewer"], q["at"] = actor, now_iso()
            st["metadata"][k] = v
            audit(st, actor, "update_metadata", k, old, v, reason)
        if st["type"] == "pt" and "test_completed" in changes:
            from .pt.pipeline import summary
            st["pt"]["summary"] = summary(st)
        return save_state(st)


def update_asset(aid, actor, asset_id, purpose=None, finding_id=None, caption=None, status=None):
    with assessment_lock(aid):
        st = load_state(aid, actor)
        a = next((x for x in st["assets"] if x["asset_id"] == asset_id), None)
        if not a:
            raise ServiceError("Asset not found", 404)
        old = {k: a.get(k) for k in ("purpose", "finding_id", "caption", "status")}
        if purpose is not None:
            a["purpose"] = purpose or None
        if finding_id is not None:
            a["finding_id"] = finding_id or None
        if caption is not None:
            a["caption"] = caption
        if status is not None:
            a["status"] = status
        audit(st, actor, "update_asset", asset_id, old, {k: a.get(k) for k in old})
        return save_state(st)


def audit_log(aid, actor):
    load_state(aid, actor)
    return get_store().read_lines(_p(aid, "audit.jsonl"))


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------
def export_report(aid, actor, mode):
    _guard_idle(aid)
    if mode not in ("draft", "reviewed"):
        raise ServiceError("mode must be draft or reviewed")
    with assessment_lock(aid):
        st = load_state(aid, actor)
        key = "isra_template_path" if st["type"] == "isra" else "pt_template_path"
        if not find_template(st["type"]):
            raise ServiceError(
                f"The approved {st['type'].upper()} Word template has not been uploaded yet. "
                "An administrator must upload it under Administration -> Approved templates "
                f"(expected at {SETTINGS[key]} in the storage folder), then export again.")
        if st["type"] == "isra":
            from .isra.export import build_report, export_gates
        else:
            from .pt.export import build_report, export_gates
        issues = export_gates(st)
        blocking = [i for i in issues if i["level"] == "block"]
        if mode == "reviewed" and blocking:
            return {"ok": False, "issues": issues}
        snapshot = copy.deepcopy(st)
        snap_path = _p(aid, "snapshots", f"rev_{st['revision']}.json")
        get_store().write_json(snap_path, snapshot)
        data, build_issues = build_report(snapshot, mode)
        rid = seq_id("RPT", [r["report_id"] for r in st.get("reports", [])])
        fname = f"{rid}_{'DRAFT' if mode == 'draft' else 'REVIEWED'}_{st['type'].upper()}_rev{st['revision']}.docx"
        path = _p(aid, "exports", fname)
        get_store().write_bytes(path, data)
        rec = {"report_id": rid, "mode": mode, "revision": st["revision"], "path": path, "filename": fname,
               "sha256": sha256(data), "created_by": actor, "created_at": now_iso(), "snapshot": snap_path,
               "issues": issues + build_issues, "ruleset": RULESET_VERSION}
        st.setdefault("reports", []).append(rec)
        audit(st, actor, "export_report", rid, None, {"mode": mode, "revision": st["revision"], "sha256": rec["sha256"]})
        save_state(st)
        return {"ok": True, "report": rec, "issues": issues + build_issues}


def get_report(aid, actor, report_id):
    st = load_state(aid, actor)
    r = next((x for x in st.get("reports", []) if x["report_id"] == report_id), None)
    if not r:
        raise ServiceError("Report not found", 404)
    return r["filename"], get_store().read_bytes(r["path"])


def template_status():
    return {"isra": bool(find_template("isra")), "pt": bool(find_template("pt")),
            "isra_file": find_template("isra"), "pt_file": find_template("pt")}


def upload_template(kind, data, actor):
    from .config import SETTINGS
    from docx import Document
    try:
        Document(io.BytesIO(data))
    except Exception:
        raise ServiceError("Not a valid .docx file")
    path = SETTINGS["isra_template_path"] if kind == "isra" else SETTINGS["pt_template_path"]
    get_store().write_bytes(path, data)
    get_store().append_line("templates/audit.jsonl", {"at": now_iso(), "actor": actor, "kind": kind, "sha256": sha256(data)})
    return template_status()
