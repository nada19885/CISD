"""
CR Summarizer and BRD vs ISRA-questionnaire Gap Detector.

Ported from the existing Streamlit portal WITHOUT changing their logic: same parsing approach, same
system prompts, same user-prompt layout, same single LLM call each. One addition: PDF pages without a text layer
(scanned pages) are read by OCR with the multimodal model instead of being silently empty. Only the transport changed
(Flask + background thread instead of st.session_state) and the call goes through the shared LLM
adapter (same LLM Mesh model, untrusted-content notice, <think> stripping).
Each result is saved in the managed folder (cr_summaries/<id>.json and gap_analyses/<id>.json: file names, who, when,
the result text) so it can be opened again later. The uploaded documents themselves are not stored, and nothing is
logged.
"""
import io
import re
import threading
import time
import uuid

from .config import SETTINGS
from .llm import complete_text
from .storage import get_store
from .util import new_id, now_iso

CR_SYSTEM_PROMPT = """You are an expert Cybersecurity Advisor at Banque Saudi Fransi. Your task is to extract, summarize, and outline key metrics from a Change Request (CR) document.

Structure your response in Markdown under three main sections:
1. **Key Scope Details** (Functional adjustments, business goals, and timeline)
2. **Core Security Implications** (Impacted endpoints, network paths, modifications to APIs, or AD integrations)
3. **Main Summary Points** (Key operational takeaways)"""

GAP_SYSTEM_PROMPT = """You are a critical Cybersecurity Auditor at Banque Saudi Fransi. Your job is to compare a Business Requirements Document (BRD) with responses from an Information Security Risk Assessment (ISRA) Questionnaire.

Identify and map all logical contradictions, security gaps, or structural discrepancies between what is described in the BRD and what is committed/declared in the Questionnaire.

Format your output in a Markdown table with these exact columns:
- **BRD System Description** (Reference the conflicting passage)
- **Questionnaire Response** (Reference the conflicting cell/declaration value)
- **Identified Gap / Inconsistency** (Explain why they are contradictory)
- **Risk Severity** (Critical / High / Medium / Low)"""


class ToolError(Exception):
    pass


# ---------------------------------------------------------------------------
# parsing (same behaviour as the Streamlit helpers)
# ---------------------------------------------------------------------------
def parse_doc_to_text(filename, data):
    """Extracts raw text from a PDF or DOCX file for LLM processing."""
    name = filename.lower()
    if name.endswith(".docx"):
        from docx import Document
        doc = Document(io.BytesIO(data))
        return "\n".join(p.text for p in doc.paragraphs if p.text.strip()).strip()
    if name.endswith(".pdf"):
        try:
            import pdfplumber
        except ImportError as e:
            raise ToolError("Missing PDF dependency: install 'pdfplumber' in the code env or upload a .docx file.") from e
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            pages = [page.extract_text() for page in pdf.pages]
        # scanned pages (no text layer) are read by OCR with the multimodal model; the rest is unchanged
        scanned = [i + 1 for i, t in enumerate(pages) if len((t or "").strip()) < 30]
        if scanned and SETTINGS.get("ocr_enabled", True) and SETTINGS.get("ocr_scanned_pdf_pages", True):
            from .ocr import read_pdf_pages
            read, errors = read_pdf_pages(data, scanned)
            for p, text in read.items():
                pages[p - 1] = text
            if errors and not any((t or "").strip() for t in pages):
                raise ToolError("The PDF is scanned and OCR could not read it: " + errors[0])
        return "\n".join(t for t in pages if t).strip()
    raise ToolError("Only PDF or DOCX documents are accepted.")


def parse_spreadsheet_to_text(filename, data):
    """Converts an Excel/CSV questionnaire into the same per-sheet text dump the portal used."""
    import pandas as pd
    out = []
    if filename.lower().endswith(".csv"):
        df = pd.read_csv(io.BytesIO(data))
        out.append(f"--- Dataset: {filename} ---")
        out.append(df.to_string(index=False))
    elif filename.lower().endswith(".xlsx"):
        xl = pd.ExcelFile(io.BytesIO(data), engine="openpyxl")
        for sheet in xl.sheet_names:
            df = pd.read_excel(io.BytesIO(data), sheet_name=sheet, engine="openpyxl")
            out.append(f"\n--- Sheet: {sheet} ---")
            out.append(df.to_string(index=False))
    else:
        raise ToolError("Only .xlsx or .csv questionnaires are accepted.")
    return "\n".join(out).strip()


def _check_size(data):
    if len(data) > SETTINGS["max_upload_mb"] * 1024 * 1024:
        raise ToolError(f"File exceeds {SETTINGS['max_upload_mb']} MB.")


# ---------------------------------------------------------------------------
# the two tools
# ---------------------------------------------------------------------------
def cr_summary(filename, data):
    _check_size(data)
    cr_text = parse_doc_to_text(filename, data)
    if not cr_text:
        raise ToolError("No readable text found in the Change Request document.")
    return complete_text("CR_SUMMARY", CR_SYSTEM_PROMPT, f"Change Request Document:\n\n{cr_text}")


# ---------------------------------------------------------------------------
# saved results (CR summaries and BRD gap analyses)
# ---------------------------------------------------------------------------
SAVED = {
    "cr": {"prefix": "cr_summaries/", "id": "CR", "noun": "summary"},
    "gap": {"prefix": "gap_analyses/", "id": "GA", "noun": "gap analysis"},
}
_LIST_FIELDS = ("id", "file_name", "file_size", "questionnaire_name", "questionnaire_size", "created_by", "created_at")


def _kind(kind):
    if kind not in SAVED:
        raise ToolError("Unknown tool")
    return SAVED[kind]


def _can_see(rec, actor):
    from .service import ADMIN_USERS
    return SETTINGS.get("open_access") or actor == rec.get("created_by") or actor in ADMIN_USERS


def _saved_path(kind, sid):
    k = _kind(kind)
    if not re.fullmatch(k["id"] + r"[0-9a-f]{10}", str(sid or "")):
        raise ToolError(f"Unknown saved {k['noun']}")
    return f"{k['prefix']}{sid}.json"


def _save(kind, actor, text, **fields):
    """Stores the result text with who/when and the source file names (never the uploaded files)."""
    rec = dict(fields, id=new_id(SAVED[kind]["id"]), created_by=actor, created_at=now_iso(), result=text)
    try:
        get_store().write_json(_saved_path(kind, rec["id"]), rec)
        saved = {k: rec[k] for k in _LIST_FIELDS if k in rec}
    except Exception as e:  # noqa: BLE001  - the result is still shown even if saving fails
        saved = {"error": f"The {SAVED[kind]['noun']} could not be saved: {e}"}
    return {"result": text, "saved": saved}


def cr_summary_saved(actor, filename, data):
    """Runs the CR summary (unchanged) and saves the result. Returns {'result', 'saved'}."""
    return _save("cr", actor, cr_summary(filename, data), file_name=filename, file_size=len(data))


def gap_analysis_saved(actor, brd_name, brd_data, q_name, q_data):
    """Runs the BRD gap analysis (unchanged) and saves the result. Returns {'result', 'saved'}."""
    return _save("gap", actor, gap_analysis(brd_name, brd_data, q_name, q_data), file_name=brd_name,
                 file_size=len(brd_data), questionnaire_name=q_name, questionnaire_size=len(q_data))


def list_saved(kind, actor, limit=500):
    store, out = get_store(), []
    for p in store.list(_kind(kind)["prefix"]):
        rec = store.read_json(p, None)
        if isinstance(rec, dict) and _can_see(rec, actor):
            out.append({k: rec.get(k) for k in _LIST_FIELDS if k in rec})
    out.sort(key=lambda r: r.get("created_at") or "", reverse=True)
    return out[:limit]


def get_saved(kind, actor, sid):
    rec = get_store().read_json(_saved_path(kind, sid), None)
    if not isinstance(rec, dict) or not _can_see(rec, actor):
        raise ToolError(f"Unknown saved {SAVED[kind]['noun']}")
    return rec


def delete_saved(kind, actor, sid):
    get_saved(kind, actor, sid)
    get_store().delete(_saved_path(kind, sid))
    return {"deleted": sid}


def gap_analysis(brd_name, brd_data, q_name, q_data):
    _check_size(brd_data)
    _check_size(q_data)
    brd_text = parse_doc_to_text(brd_name, brd_data)
    isra_text = parse_spreadsheet_to_text(q_name, q_data)
    if not brd_text or not isra_text:
        raise ToolError("Both the BRD and the questionnaire must contain readable content.")
    user_context = f"""
=== BUSINESS REQUIREMENTS DOCUMENT ===
{brd_text}

=== COMPLETED ISRA QUESTIONNAIRE DATA ===
{isra_text}
"""
    return complete_text("BRD_GAP", GAP_SYSTEM_PROMPT, user_context)


# ---------------------------------------------------------------------------
# background execution (LLM calls can outlast proxy timeouts); results kept in memory, per user
# ---------------------------------------------------------------------------
_JOBS = {}
_LOCK = threading.Lock()
_TTL = 3600


def start(actor, fn, *args):
    jid = uuid.uuid4().hex
    with _LOCK:
        for k in [k for k, j in _JOBS.items() if time.time() - j["created"] > _TTL]:
            _JOBS.pop(k, None)
        _JOBS[jid] = {"actor": actor, "status": "running", "result": None, "saved": None, "error": None,
                      "created": time.time()}

    def run():
        try:
            res = fn(*args)
            saved = None
            if isinstance(res, dict) and "result" in res:
                res, saved = res["result"], res.get("saved")
            with _LOCK:
                _JOBS[jid].update(status="done", result=res, saved=saved)
        except ToolError as e:
            with _LOCK:
                _JOBS[jid].update(status="error", error=str(e))
        except Exception as e:  # noqa: BLE001
            with _LOCK:
                _JOBS[jid].update(status="error", error=f"Processing failed: {type(e).__name__}: {str(e)[:200]}")

    threading.Thread(target=run, daemon=True).start()
    return jid


def status(actor, jid):
    with _LOCK:
        j = _JOBS.get(jid)
        if not j or j["actor"] != actor:
            raise ToolError("Unknown job")
        return {"status": j["status"], "result": j["result"], "saved": j.get("saved"), "error": j["error"]}
