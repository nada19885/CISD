# =============================================================================
# CISD Assessment Workbench - Dataiku Standard Webapp: "Python backend" tab.
#
# Dataiku provides the Flask `app` object; the HTML/CSS/JS tabs call these routes with
# getWebAppBackendUrl('/api/...'). All business logic lives in the project library
# (python/cisd); this file only maps HTTP <-> library calls, resolves the Dataiku user
# and enforces per-assessment access through the library.
# Locally (no Dataiku) `run_local.py` creates the Flask app and imports this module.
# =============================================================================
import io
import logging
import os

from flask import jsonify, request, send_file

try:
    app  # noqa: F821 - injected by Dataiku
except NameError:  # local development
    from flask import Flask
    app = Flask(__name__)

from cisd import edits, service, storage, tools  # noqa: E402
from cisd.config import (IMPACT_LABELS, ISRA_DOC_ROLES, ISRA_RISK_AREAS, LIKELIHOOD_LABELS,  # noqa: E402
                         OWASP_2021, PT_DOC_ROLES, PT_IMPACTS, PT_LIKELIHOODS, PT_SEVERITIES, SETTINGS)
from cisd.isra.catalogue import (APP_FIELDS, CONTROL_SECTIONS, CONTROLS, PROCESS_MATRIX_COLUMNS,  # noqa: E402
                                 QA_ITEMS, STAKEHOLDER_ROLES, STRUCTURED_FIELDS)
from cisd.pt.pipeline import CONTEXT_FIELDS, SCOPE_FIELDS  # noqa: E402

log = logging.getLogger("cisd.webapp")
app.config["MAX_CONTENT_LENGTH"] = (SETTINGS["max_upload_mb"] * 4 + 5) * 1024 * 1024


# -----------------------------------------------------------------------------
# identity
# -----------------------------------------------------------------------------
def actor():
    """The logged-in Dataiku user (never trusted from the request body)."""
    local = os.environ.get("CISD_LOCAL_USER")
    if local:
        return request.headers.get("X-Local-User") or local
    import dataiku
    info = dataiku.api_client().get_auth_info_from_browser_headers(dict(request.headers))
    return info["authIdentifier"]


def is_admin(user):
    return bool(SETTINGS.get("open_access")) or user in service.ADMIN_USERS


# -----------------------------------------------------------------------------
# error handling
# -----------------------------------------------------------------------------
@app.errorhandler(service.ServiceError)
def _service_error(e):
    return jsonify({"error": str(e)}), e.code


@app.errorhandler(tools.ToolError)
def _tool_error(e):
    return jsonify({"error": str(e)}), 400


@app.errorhandler(storage.StorageError)
def _storage_error(e):
    log.error("Storage: %s", e)
    return jsonify({"error": str(e)}), 503


@app.errorhandler(413)
def _too_large(e):
    return jsonify({"error": f"Upload too large (max {SETTINGS['max_upload_mb']} MB per file)."}), 413


@app.errorhandler(Exception)
def _unexpected(e):
    if hasattr(e, "code") and hasattr(e, "description"):  # werkzeug HTTP errors
        return jsonify({"error": e.description}), e.code
    log.exception("Unhandled backend error")  # stack only; request content is not logged
    return jsonify({"error": "Internal error - see the webapp backend log."}), 500


def body():
    return request.get_json(silent=True) or {}


def ok(st=None, **extra):
    out = {"ok": True}
    if st is not None:
        out["state"] = st
    out.update(extra)
    return jsonify(out)


def _file(data, filename, mimetype=None, inline=False):
    return send_file(io.BytesIO(data), download_name=filename, as_attachment=not inline,
                     mimetype=mimetype or "application/octet-stream")


# -----------------------------------------------------------------------------
# reference data for the UI
# -----------------------------------------------------------------------------
@app.route("/api/me")
def me():
    u = actor()
    return jsonify({"user": u, "admin": is_admin(u), "open_access": bool(SETTINGS.get("open_access")),
                    "llm_id": SETTINGS["llm_id"], "multimodal_llm_id": SETTINGS["multimodal_llm_id"]})  # effective id: /api/llm/test


@app.route("/api/environment")
def environment():
    """Library versions / usability in the webapp code env (no document data)."""
    from cisd.compat import environment_report
    return jsonify(environment_report())


@app.route("/api/modules")
def modules():
    """Self-check of the project library: imports every module and reports failures (detects stale/partial copies)."""
    import importlib
    names = ["config", "util", "storage", "llm", "compat", "ingest", "ocr", "facts", "service", "edits", "pipelines", "docx_engine",
             "tools", "isra.catalogue", "isra.answers", "isra.rules", "isra.risk", "isra.export", "pt.pipeline", "pt.export"]
    out = {}
    for n in names:
        try:
            importlib.import_module("cisd." + n)
            out[n] = None
        except Exception as e:  # noqa: BLE001
            out[n] = f"{e.__class__.__name__}: {str(e)[:200]}"
    return jsonify(out)


@app.route("/api/llm/test")
def llm_test():
    """One tiny model call + the LLM ids visible to this project (no document data involved)."""
    from cisd import llm
    return jsonify(llm.diagnose())


@app.route("/api/meta")
def meta():
    return jsonify({
        "isra": {"app_fields": APP_FIELDS, "structured": STRUCTURED_FIELDS, "controls": CONTROLS,
                 "control_sections": CONTROL_SECTIONS, "risk_areas": ISRA_RISK_AREAS,
                 "impact_labels": IMPACT_LABELS, "likelihood_labels": LIKELIHOOD_LABELS, "qa_items": QA_ITEMS,
                 "stakeholder_roles": STAKEHOLDER_ROLES, "process_columns": PROCESS_MATRIX_COLUMNS,
                 "doc_roles": sorted(ISRA_DOC_ROLES)},
        "pt": {"scope_fields": [{"id": k, "label": lbl, "rule": r} for k, lbl, r in SCOPE_FIELDS],
               "context_fields": [{"id": k, "rule": r} for k, r in CONTEXT_FIELDS],
               "severities": PT_SEVERITIES, "impacts": PT_IMPACTS, "likelihoods": PT_LIKELIHOODS,
               "owasp": OWASP_2021, "doc_roles": sorted(PT_DOC_ROLES)},
        "max_upload_mb": SETTINGS["max_upload_mb"],
        "ocr_enabled": bool(SETTINGS.get("ocr_enabled", True)),
    })


# -----------------------------------------------------------------------------
# assessments
# -----------------------------------------------------------------------------
@app.route("/api/assessments", methods=["GET"])
def list_assessments():
    return jsonify(service.list_assessments(actor()))


@app.route("/api/assessments", methods=["POST"])
def create_assessment():
    b = body()
    st = service.create_assessment(b.get("type"), b.get("name", ""), actor(), b.get("members") or [])
    return ok(st)


@app.route("/api/assessments/<aid>")
def get_assessment(aid):
    st = service.load_state(aid, actor())
    return jsonify({"state": st, "job": service.running_job(aid)})


@app.route("/api/assessments/<aid>/access", methods=["POST"])
def set_access(aid):
    return ok(service.update_access(aid, actor(), body().get("members") or []))


# -----------------------------------------------------------------------------
# documents & evidence
# -----------------------------------------------------------------------------
@app.route("/api/assessments/<aid>/documents", methods=["POST"])
def upload_documents(aid):
    """Several files in one request (business + technical questionnaires, BRD, minutes, ...)."""
    u = actor()
    files = request.files.getlist("files")
    roles = request.form.getlist("roles")
    if not files:
        raise service.ServiceError("No files received.")
    results, st = [], None
    for i, f in enumerate(files):
        role = roles[i] if i < len(roles) else "other"
        try:
            st = service.add_document(aid, u, f.filename, f.read(), role)
            results.append({"filename": f.filename, "ok": True})
        except service.ServiceError as e:
            results.append({"filename": f.filename, "ok": False, "error": str(e)})
    if st is None:
        st = service.load_state(aid, u)
    return ok(st, results=results)


@app.route("/api/assessments/<aid>/documents/<doc_id>/role", methods=["POST"])
def doc_role(aid, doc_id):
    return ok(service.set_document_role(aid, actor(), doc_id, body().get("role")))


@app.route("/api/assessments/<aid>/documents/<doc_id>/remove", methods=["POST"])
def doc_remove(aid, doc_id):
    return ok(service.remove_document(aid, actor(), doc_id, body().get("reason")))


@app.route("/api/assessments/<aid>/documents/<doc_id>/original")
def doc_original(aid, doc_id):
    name, data = service.get_original(aid, actor(), doc_id)
    return _file(data, name)


@app.route("/api/assessments/<aid>/documents/<doc_id>/blocks")
def doc_blocks(aid, doc_id):
    return jsonify(service.document_blocks(aid, actor(), doc_id))


@app.route("/api/assessments/<aid>/assets/<asset_id>")
def asset(aid, asset_id):
    a, data = service.get_asset(aid, actor(), asset_id)
    mt = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
          ".bmp": "image/bmp", ".emf": "image/emf", ".wmf": "image/wmf"}.get(a["ext"].lower())
    return _file(data, asset_id + a["ext"], mt, inline=True)


@app.route("/api/assessments/<aid>/assets/<asset_id>", methods=["POST"])
def asset_update(aid, asset_id):
    b = body()
    return ok(service.update_asset(aid, actor(), asset_id, purpose=b.get("purpose"), finding_id=b.get("finding_id"),
                                   caption=b.get("caption"), status=b.get("status")))


@app.route("/api/assessments/<aid>/evidence", methods=["POST"])
def evidence(aid):
    b = body()
    return jsonify(service.evidence_view(aid, actor(), b.get("block_ids"), b.get("fact_ids")))


# -----------------------------------------------------------------------------
# processing jobs
# -----------------------------------------------------------------------------
@app.route("/api/assessments/<aid>/jobs", methods=["POST"])
def start_job(aid):
    b = body()
    params = {k: v for k, v in (b.get("params") or {}).items() if k in ("only_controls", "finding_ids")}
    return jsonify(service.start_job(aid, actor(), b.get("stage"), **params))


@app.route("/api/jobs/<jid>")
def job(jid):
    j = service.job_status(jid)
    service.load_state(j["aid"], actor())  # access check
    return jsonify(j)


# -----------------------------------------------------------------------------
# metadata, audit, export
# -----------------------------------------------------------------------------
@app.route("/api/assessments/<aid>/metadata", methods=["POST"])
def metadata(aid):
    b = body()
    return ok(service.update_metadata(aid, actor(), b.get("changes") or {}, b.get("reason")))


@app.route("/api/assessments/<aid>/audit")
def audit(aid):
    return jsonify(service.audit_log(aid, actor()))


@app.route("/api/assessments/<aid>/gates")
def gates(aid):
    st = service.load_state(aid, actor())
    if st["type"] == "isra":
        from cisd.isra.export import export_gates
    else:
        from cisd.pt.export import export_gates
    return jsonify(export_gates(st))


@app.route("/api/assessments/<aid>/export", methods=["POST"])
def export(aid):
    return jsonify(service.export_report(aid, actor(), body().get("mode", "draft")))


@app.route("/api/assessments/<aid>/reports/<rid>")
def report(aid, rid):
    name, data = service.get_report(aid, actor(), rid)
    return _file(data, name, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")


# -----------------------------------------------------------------------------
# ISRA review & edits
# -----------------------------------------------------------------------------
@app.route("/api/assessments/<aid>/isra/answers/<qid>", methods=["POST"])
def isra_answer(aid, qid):
    b = body()
    return ok(edits.edit_answer(aid, actor(), qid, b.get("value"), b.get("reason"), b.get("evidence_note"),
                                b.get("status") or "answered"))


@app.route("/api/assessments/<aid>/isra/answers/<qid>/revert", methods=["POST"])
def isra_revert(aid, qid):
    return ok(edits.revert_answer(aid, actor(), qid, body().get("reason")))


@app.route("/api/assessments/<aid>/isra/controls/<cid>", methods=["POST"])
def isra_control(aid, cid):
    b = body()
    return ok(edits.set_control_decision(aid, actor(), cid, b.get("validation") or None, b.get("reason")))


@app.route("/api/assessments/<aid>/isra/findings", methods=["POST"])
def isra_add_finding(aid):
    b = body()
    return ok(edits.add_finding(aid, actor(), b.get("data") or {}, b.get("reason")))


@app.route("/api/assessments/<aid>/isra/findings/<fid>", methods=["POST"])
def isra_edit_finding(aid, fid):
    b = body()
    return ok(edits.edit_finding(aid, actor(), fid, b.get("changes") or {}, b.get("reason")))


@app.route("/api/assessments/<aid>/isra/findings/<fid>/review", methods=["POST"])
def isra_review(aid, fid):
    b = body()
    return ok(edits.review_finding(aid, actor(), fid, b.get("decision"), b.get("reason")))


@app.route("/api/assessments/<aid>/isra/residuals", methods=["POST"])
def isra_residual(aid):
    b = body()
    return ok(edits.upsert_residual(aid, actor(), b.get("data") or {}, b.get("reason")))


@app.route("/api/assessments/<aid>/isra/residuals/<rid>/delete", methods=["POST"])
def isra_residual_delete(aid, rid):
    return ok(edits.delete_residual(aid, actor(), rid, body().get("reason")))


# -----------------------------------------------------------------------------
# PT review & edits
# -----------------------------------------------------------------------------
@app.route("/api/assessments/<aid>/pt/candidates", methods=["POST"])
def pt_manual(aid):
    b = body()
    return ok(edits.pt_manual_candidate(aid, actor(), b.get("name"), b.get("observation"), b.get("ratings") or {}))


@app.route("/api/assessments/<aid>/pt/candidates/<cid>/confirm", methods=["POST"])
def pt_confirm(aid, cid):
    b = body()
    return ok(edits.pt_confirm(aid, actor(), cid, b.get("note"), b.get("scope_note")))


@app.route("/api/assessments/<aid>/pt/candidates/<cid>/reject", methods=["POST"])
def pt_reject(aid, cid):
    return ok(edits.pt_reject(aid, actor(), cid, body().get("reason")))


@app.route("/api/assessments/<aid>/pt/scope/<field>", methods=["POST"])
def pt_scope(aid, field):
    b = body()
    return ok(edits.pt_edit_scope(aid, actor(), field, b.get("value"), b.get("reason")))


@app.route("/api/assessments/<aid>/pt/findings/<fid>", methods=["POST"])
def pt_finding(aid, fid):
    b = body()
    return ok(edits.pt_edit_finding(aid, actor(), fid, b.get("changes") or {}, b.get("reason")))


@app.route("/api/assessments/<aid>/pt/findings/<fid>/review", methods=["POST"])
def pt_review(aid, fid):
    b = body()
    return ok(edits.pt_review_finding(aid, actor(), fid, b.get("decision"), b.get("reason")))


@app.route("/api/assessments/<aid>/pt/findings/<fid>/remove", methods=["POST"])
def pt_remove(aid, fid):
    b = body()
    return ok(edits.pt_remove_finding(aid, actor(), fid, b.get("reason"), restore=bool(b.get("restore"))))


@app.route("/api/assessments/<aid>/pt/order", methods=["POST"])
def pt_order(aid):
    return ok(edits.pt_reorder(aid, actor(), body().get("order") or []))


@app.route("/api/assessments/<aid>/pt/tools", methods=["POST"])
def pt_tools(aid):
    b = body()
    return ok(edits.pt_set_tools(aid, actor(), b.get("tools") or [], b.get("reason")))


@app.route("/api/assessments/<aid>/pt/findings/<fid>/propose-catalogue", methods=["POST"])
def pt_propose(aid, fid):
    return jsonify(edits.pt_propose_catalogue(aid, actor(), fid, body().get("reason")))


# -----------------------------------------------------------------------------
# PT catalogue & templates (administration)
# -----------------------------------------------------------------------------
@app.route("/api/catalogue")
def catalogue():
    from cisd.pt.pipeline import load_catalogue
    return jsonify(load_catalogue())


@app.route("/api/catalogue/proposals/<pid>/approve", methods=["POST"])
def catalogue_approve(pid):
    u = actor()
    if not is_admin(u):
        raise service.ServiceError("Only catalogue approvers (ADMIN_USERS) can approve catalogue entries.", 403)
    b = body()
    return jsonify(edits.approve_catalogue_proposal(u, pid, b.get("entry") or {}, b.get("reason")))


@app.route("/api/templates")
def templates():
    return jsonify(service.template_status())


@app.route("/api/templates/<kind>", methods=["POST"])
def template_upload(kind):
    u = actor()
    if not is_admin(u):
        raise service.ServiceError("Only administrators (ADMIN_USERS) can replace the approved templates.", 403)
    if kind not in ("isra", "pt"):
        raise service.ServiceError("kind must be isra or pt")
    f = request.files.get("file")
    if not f:
        raise service.ServiceError("No file received.")
    return jsonify(service.upload_template(kind, f.read(), u))


# -----------------------------------------------------------------------------
# CR Summarizer & BRD gap detector (logic unchanged from the previous portal)
# -----------------------------------------------------------------------------
@app.route("/api/tools/cr", methods=["POST"])
def tool_cr():
    f = request.files.get("cr")
    if not f:
        raise tools.ToolError("Upload a Change Request document (PDF/DOCX).")
    who = actor()
    return jsonify({"job_id": tools.start(who, tools.cr_summary_saved, who, f.filename, f.read())})


@app.route("/api/tools/<kind>/saved")
def tool_saved_list(kind):
    return jsonify(tools.list_saved(kind, actor()))


@app.route("/api/tools/<kind>/saved/<sid>", methods=["GET", "DELETE"])
def tool_saved_one(kind, sid):
    if request.method == "DELETE":
        return jsonify(tools.delete_saved(kind, actor(), sid))
    return jsonify(tools.get_saved(kind, actor(), sid))


@app.route("/api/tools/gap", methods=["POST"])
def tool_gap():
    brd, q = request.files.get("brd"), request.files.get("questionnaire")
    if not brd or not q:
        raise tools.ToolError("Upload both the BRD (PDF/DOCX) and the completed ISRA questionnaire (Excel).")
    who = actor()
    return jsonify({"job_id": tools.start(who, tools.gap_analysis_saved, who, brd.filename, brd.read(), q.filename,
                                          q.read())})


@app.route("/api/tools/jobs/<jid>")
def tool_job(jid):
    return jsonify(tools.status(actor(), jid))


