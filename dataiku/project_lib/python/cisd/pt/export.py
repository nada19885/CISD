"""
Grey Box Penetration Testing report: fills TEMPLATE_PT.docx IN PLACE from the frozen assessment state.

Source of truth (Population Specification): confirmed + reviewed findings only. The summary paragraph,
count table, chart and the 7-column summary table are all derived from the same finding records.
Methodology (Section 7) and Appendix 1 are preserved unchanged. Nothing is invented: unknown values print
'Pending review' in a draft; a reviewed export is blocked by export_gates() until they are resolved.
"""
import re
from datetime import date, datetime

from docx.oxml.ns import qn

from .. import docx_engine as E
from ..config import OWASP_2021, PT_SEVERITIES, SETTINGS
from ..storage import find_template, get_store
from .pipeline import SCOPE_FIELDS, report_findings, summary

# Example content of the supplied OFSAA report that must never survive into a generated report.
SAMPLE_TOKENS = ["OFSAA", "Oracle Financial Services", "ofsawebdev", "10.10.130.201", "Rakan Alharbi",
                 "Mohammad Niyaz", "Abdulrahman Bajabaa", "Muawiyah", "22-Oct-2025", "22 October 2025",
                 "BSF/ISMS/PT/2025/80", "Burp Proxy is a tool"]
SIGNOFF_ROWS = {"application technical owner": "technical_owner", "business technical owner": "business_owner",
                "cisd team": "cisd_rep"}
EVIDENCE_PURPOSES = {"finding_evidence", "screenshot", "evidence"}


# ---------------------------------------------------------------------------
# gates
# ---------------------------------------------------------------------------
def export_gates(st):
    issues = []

    def add(level, msg):
        issues.append({"level": level, "message": msg})

    pt = st.get("pt", {})
    md = st["metadata"]
    fs = report_findings(st)
    if not fs and md.get("test_completed") is not True:
        add("block", "No confirmed findings and the test is not marked completed: missing testing results are "
                     "not zero findings.")
    undecided = [c for c in pt.get("candidates", []) if c.get("decision") not in ("confirmed", "rejected")]
    if undecided:
        add("block", f"{len(undecided)} finding candidate(s) are neither confirmed nor rejected by the tester.")
    for f in fs:
        label = f"Finding {f['number']} '{f['name']}'"
        if f.get("review_status") != "approved":
            add("block", f"{label} is not approved.")
        if f.get("stale"):
            add("block", f"{label} is stale (evidence/ratings changed) - redraft or re-review.")
        for k in ("severity", "impact", "likelihood"):
            if not f["ratings"][k].get("value"):
                add("block", f"{label}: {k.title()} is pending.")
        for flag in f.get("rating_flags") or []:
            add("warn", f"{label}: {flag}")
        for a in _evidence_assets(st, f):
            if not (a.get("caption") or "").strip():
                add("block", f"{label}: screenshot {a['asset_id']} has no tester caption.")
    for k, lbl, _ in SCOPE_FIELDS:
        s = pt.get("scope", {}).get(k) or {}
        if s.get("status") == "conflict":
            add("block", f"Scope '{lbl}' has conflicting/invalid values: {s.get('reason', '')}")
        elif s.get("value") in (None, "", [], {}):
            add("block", f"Scope '{lbl}' is not confirmed.")
    tt = _scope_val(st, "testing_type")
    if tt and "grey" not in str(tt).lower() and "gray" not in str(tt).lower():
        add("warn", f"Testing type is '{tt}': the template is a Grey Box report (template mismatch).")
    tools = pt.get("tools", [])
    if not tools:
        add("block", "No tools are confirmed for Appendix 2 (never invented - tester must list them).")
    elif any(t.get("status") != "confirmed" for t in tools):
        add("block", "Some tools are proposed but not confirmed by the tester.")
    if not md.get("report_date"):
        add("block", "Report issue date is not set.")
    if not md.get("doc_reference"):
        add("block", "BSF document reference is not set (example reference is never reused).")
    if not md.get("doc_history"):
        add("block", "Document history is empty (actual author/reviewer entries required).")
    poss = [c for c in pt.get("candidates", []) if c.get("possible_duplicates") and c.get("decision") == "confirmed"]
    if poss:
        add("warn", f"{len(poss)} confirmed finding(s) were flagged as possible duplicates - confirm reporting unit.")
    unassigned = [a for a in st.get("assets", []) if a.get("purpose") in EVIDENCE_PURPOSES and not a.get("finding_id")]
    if unassigned:
        add("warn", f"{len(unassigned)} evidence image(s) are not linked to a finding and will not be printed.")
    for key in SIGNOFF_ROWS.values():
        if not (md.get("signoffs", {}).get(key) or {}).get("name"):
            add("warn", f"Signoff name for '{key.replace('_', ' ')}' is not set.")
    add("warn", "Template inconsistency kept: Introduction refers to methodology as 'section 3' while the heading "
                "is Section 7; Appendix 1 text says 'Critical' while the table says 'Very High' (CISD to confirm).")
    return issues


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
class Ctx:
    def __init__(self, st, mode):
        self.st, self.mode = st, mode
        self.pending = "Pending review" if mode == "draft" else "Not Provided"


def _scope(st, k):
    return (st.get("pt", {}).get("scope", {}) or {}).get(k) or {}


def _scope_val(st, k):
    s = _scope(st, k)
    return s.get("value") if s.get("status") != "unknown" else None


def _fmt_date(v, style="long"):
    """ISO or free text -> '22 October 2025' (long) / '22-Oct-2025' (short). Free text is kept as given."""
    if not v:
        return None
    if isinstance(v, (date, datetime)):
        d = v
    else:
        s = str(v).strip()
        d = None
        for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%d/%m/%Y", "%d-%m-%Y"):
            try:
                d = datetime.strptime(s[:len(datetime.now().strftime(fmt))] if "T" in fmt else s, fmt)
                break
            except ValueError:
                continue
        if d is None:
            return s
    return d.strftime("%d %B %Y" if style == "long" else "%d-%b-%Y")


def _iso(v):
    try:
        return datetime.strptime(str(v)[:10], "%Y-%m-%d").strftime("%Y-%m-%dT00:00:00Z")
    except (ValueError, TypeError):
        return None


def _set_date_sdt(sdt, value):
    """Sets a date content control's text and, when parseable, its stored date."""
    E.set_sdt_text(sdt, _fmt_date(value) or "")
    pr = sdt.find(qn("w:sdtPr"))
    d = pr.find(qn("w:date"))
    iso = _iso(value)
    if d is not None:
        if iso:
            d.set(qn("w:fullDate"), iso)
        elif d.get(qn("w:fullDate")) is not None:
            del d.attrib[qn("w:fullDate")]


def _show(v, c):
    if v in (None, "", [], {}):
        return c.pending
    if isinstance(v, list):
        return "\n".join(str(x.get("value") if isinstance(x, dict) else x) for x in v)
    if isinstance(v, dict):
        return "; ".join(f"{k}: {x}" for k, x in v.items() if x not in (None, ""))
    return str(v)


def _evidence_assets(st, f):
    return [a for a in st.get("assets", []) if a.get("finding_id") == f["finding_id"]
            and a.get("purpose") in EVIDENCE_PURPOSES and a.get("status") != "rejected"]


def _rating_text(f, k, c):
    r = f["ratings"][k]
    v = r.get("value")
    if not v:
        return c.pending
    if c.mode == "draft" and r.get("source") == "llm2_proposal":
        return f"{v} (proposed)"
    return v


def _tables(doc):
    return [t for t in doc.element.body.iter(qn("w:tbl")) if not t.xpath("ancestor::w:tbl")]


def _table_after(doc, heading_text, *header_needles):
    h = E.find_heading(doc, heading_text)
    t = E.next_table(h)
    if header_needles:
        txt = " ".join(E.cell_text(x) for x in E.cells(E.rows(t)[0])).lower()
        assert all(n.lower() in txt for n in header_needles), f"unexpected table after {heading_text}"
    return t


def _template_bytes(local_override=None):
    if local_override:
        return open(local_override, "rb").read()
    return get_store().read_bytes(find_template("pt") or SETTINGS["pt_template_path"])


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def build_report(st, mode, template_path=None):
    """Returns (docx_bytes, issues). mode = 'draft' | 'reviewed'."""
    issues = []
    doc = E.load(_template_bytes(template_path))
    c = Ctx(st, mode)
    md = st["metadata"]
    fs = report_findings(st)
    if mode == "reviewed":
        fs = [f for f in fs if f.get("review_status") == "approved"]
        for n, f in enumerate(fs, start=1):
            f["number"] = n
    summ = _summary_for(st, fs)

    name = _scope_val(st, "app_name") or (st["name"] if mode == "draft" else None) or "[Application name pending]"
    short = md.get("report_title_short") or _scope_val(st, "short_name") or name

    # --- cover (text box + VML fallback), document information, header reference ---
    E.replace_everywhere(doc, r"Of\s+OFSAA", f"Of {short}")
    rd = _fmt_date(md.get("report_date"), "short") or ("[Report date pending]" if mode == "draft" else "")
    E.replace_everywhere(doc, r"Date:\s*\d{1,2}-\w{3}-\d{4}", f"Date: {rd}")
    E.replace_everywhere(doc, r"Grey Box Penetration Testing of OFSAA", f"Grey Box Penetration Testing of {name}")
    ref = md.get("doc_reference") or "BSF/ISMS/PT/[reference pending]"
    E.replace_everywhere(doc, r"BSF/ISMS/PT/\d{4}/(?:\d+|Document index)", ref)

    _history(doc, c)
    _introduction(doc, c, name, summ)
    _scope_table(doc, c)
    _summary(doc, c, summ, fs)
    _details(doc, c, fs, issues)
    _tools(doc, c)
    _signoffs(doc, c)

    if mode == "draft":
        h = E.find_heading(doc, "Executive Summary")
        tpl = E.find_paragraph(doc, "This report documents the results")
        banner = E.new_para_like(tpl, f"DRAFT - generated from assessment revision {st['revision']}. Items marked "
                                      f"'Pending review' or '(proposed)' are not yet confirmed by the tester; this "
                                      f"draft is not approved.", bold=True, color="C00000")
        h.addprevious(banner)
    E.sync_toc(doc)
    E.request_field_update(doc)

    # residue check: no example application data may survive
    for part in E.xml_parts(doc):
        root = part._element if hasattr(part, "_element") else part.element
        text = "".join(t.text or "" for t in root.iter(qn("w:t")))
        for tok in SAMPLE_TOKENS:
            if tok in text and tok not in name:
                issues.append(f"Template example text '{tok}' still present in {part.partname}")
    return E.save(doc), issues


def _summary_for(st, fs):
    """Same aggregation as pipeline.summary(), restricted to the findings actually printed."""
    if [f["finding_id"] for f in fs] == [f["finding_id"] for f in report_findings(st)]:
        return summary(st)
    tmp = dict(st)
    tmp["pt"] = dict(st["pt"], findings=fs)
    return summary(tmp)


# ---------------------------------------------------------------------------
# sections
# ---------------------------------------------------------------------------
def _history(doc, c):
    t = None
    for tb in _tables(doc):
        hdr = " ".join(E.cell_text(x) for x in E.cells(E.rows(tb)[0])).lower()
        if "version" in hdr and "action" in hdr:
            t = tb
            break
    rows = c.st["metadata"].get("doc_history") or [None]

    def set_row(cs, d, i):
        if d is None:
            E.set_cell(cs[0], "")
            E.set_cell(cs[3], c.pending if c.mode == "draft" else "")
            return
        E.set_cell(cs[0], str(i + 1))
        sdt = E._sdt_of_cell(cs[1])
        if sdt is not None and sdt.find(qn("w:sdtPr")).find(qn("w:date")) is not None:
            _set_date_sdt(sdt, d.get("date"))
        else:
            E.set_cell(cs[1], _fmt_date(d.get("date")) or "")
        E.set_cell(cs[2], d.get("version") or "")
        E.set_cell(cs[3], d.get("name") or d.get("author") or d.get("reviewer") or "")
        action = d.get("action") or ("Reviewer" if d.get("reviewer") and not d.get("author") else
                                     "Author" if d.get("author") else "")
        E.set_cell(cs[4], action)
    E.fill_rows(t, E.rows(t)[1], rows, set_row)


def _introduction(doc, c, name, summ):
    st = c.st
    ttype = _scope_val(st, "testing_type") or "Grey Box"
    access = str(_scope_val(st, "app_access") or "").lower()
    if "internet" in access:
        exposure = " over internet"
    elif "internal" in access:
        exposure = " with access to the BSF internal network"
    else:
        exposure = " [exposure pending confirmation of Application Access]" if c.mode == "draft" else ""
    p = E.find_paragraph(doc, "BSF performed a Grey Box penetration test")
    E.set_para_text(p, f"BSF performed a {ttype} penetration test of ‘{name}’ as a part of grey-box testing activity. "
                       f"The objective of the test was to find out vulnerabilities that can be seen and compromised "
                       f"by malicious users{exposure}.")

    loc = _scope_val(st, "location")
    if loc and "bsf premises" in str(loc).lower():
        loc_s = " The activity was carried within the BSF premises."
    elif loc:
        loc_s = f" The activity was carried out at {loc}."
    else:
        loc_s = " Testing location: pending confirmation." if c.mode == "draft" else ""
    total = summ["total"]
    if total > 1:
        res = " The application was found to be vulnerable to multiple security vulnerabilities."
    elif total == 1:
        res = " The application was found to be vulnerable to one security vulnerability."
    elif summ["test_completed"]:
        res = " No security vulnerabilities were identified during the test."
    else:
        res = " Testing results are pending." if c.mode == "draft" else ""
    p = E.find_paragraph(doc, "This report documents the results")
    E.set_para_text(p, f"This report documents the results of a {ttype} penetration test activity.{loc_s}{res} "
                       f"The following sections provide details of the scope of the application security "
                       f"penetration testing.")
    # The 'section 3' methodology reference is preserved verbatim and flagged by export_gates (spec p.3).


def _scope_table(doc, c):
    st = c.st
    t = _table_after(doc, "Scope", "application information", "details")
    by_label = {lbl.lower(): k for k, lbl, _ in SCOPE_FIELDS}
    for tr in E.rows(t)[1:]:
        cs = E.cells(tr)
        key = by_label.get(E.cell_text(cs[0]).strip().lower())
        if not key:
            continue
        s = _scope(st, key)
        val = s.get("value") if s.get("status") != "unknown" else None
        conflict = s.get("status") == "conflict"
        if key == "duration":
            _duration(cs[1], val if isinstance(val, dict) else None, c, conflict)
            continue
        text = _show(val, c)
        if conflict and c.mode == "draft":
            text = f"{text} [conflict - pending review]"
        E.set_cell(cs[1], text)


def _duration(tc, d, c, conflict):
    start, end = (d or {}).get("start"), (d or {}).get("end")
    # date controls nested inside the cell ("From <date> To <date>"); the cell-level wrapper is an ancestor
    inner = [s for s in tc.iter(qn("w:sdt")) if s.find(qn("w:sdtPr")).find(qn("w:date")) is not None]
    if len(inner) >= 2 and start and end and not conflict:
        _set_date_sdt(inner[0], start)
        _set_date_sdt(inner[1], end)
        return
    if start or end:
        txt = f"From {_fmt_date(start) or c.pending} To {_fmt_date(end) or c.pending}"
        if conflict and c.mode == "draft":
            txt += " [conflict - pending review]"
    else:
        txt = c.pending
    E.set_cell(tc, txt)


def _summary(doc, c, summ, fs):
    p = E.find_paragraph(doc, "We identified have")
    para = summ["paragraph"]
    if c.mode == "draft" and summ["pending_rating"]:
        para += " Counts below include only rated findings; Total includes all confirmed findings."
    E.set_para_text(p, para + " The following table depicts the number of observed vulnerabilities.")

    t = E.next_table(p)
    cs = E.cells(E.rows(t)[1])
    vals = [summ["counts"][k] for k in PT_SEVERITIES] + [summ["total"]]
    for tc, v in zip(cs, vals):
        E.set_cell(tc, str(v))
    E.update_first_chart(doc, list(PT_SEVERITIES), [summ["counts"][k] for k in PT_SEVERITIES])

    st7 = E.next_table(t)
    rows = summ["rows"] or [None]

    def set_row(cs, r, i):
        if r is None:
            E.set_cell(cs[1], "No confirmed findings" if summ["test_completed"] else
                       ("Testing results pending" if c.mode == "draft" else ""))
            E.severity_cell(cs[2], None, "", neutral_fill="DDDDDD")
            return
        f = next(x for x in fs if x["finding_id"] == r["finding_id"])
        E.set_cell(cs[0], str(r["number"]))
        E.set_cell(cs[1], r["name"])
        E.severity_cell(cs[2], r["severity"], _rating_text(f, "severity", c), neutral_fill="DDDDDD")
        E.set_cell(cs[3], r["risk_area"] or c.pending)
        E.set_cell(cs[4], _rating_text(f, "impact", c))
        E.set_cell(cs[5], _rating_text(f, "likelihood", c))
        ne = f["new_existing"].get("value")
        if ne == "Existing" and f["new_existing"].get("ref"):
            ne = f"Existing ({f['new_existing']['ref']})"
        E.set_cell(cs[6], ne or c.pending)
    E.fill_rows(st7, E.rows(st7)[1], rows, set_row)


def _details(doc, c, fs, issues):
    st = c.st
    h1 = E.find_heading(doc, "Detailed Vulnerabilities and Recommendations")
    stop = E.find_heading(doc, "Application Penetration Testing Methodology", start=h1)
    proto_h2 = E.next_heading(h1)
    proto_tbl = E.next_table(proto_h2, stop=stop)
    proto_pb = next(e for e in E.siblings_between(proto_tbl, stop) if E.is_pagebreak(e))
    proto_p = next(e for e in E.siblings_between(h1, proto_h2) if e.tag == qn("w:p"))
    proto_h2, proto_tbl, proto_pb, proto_p = (E.clone(x) for x in (proto_h2, proto_tbl, proto_pb, proto_p))
    for e in E.siblings_between(h1, stop):
        E.remove(e)

    # Section 7-10 headings share the list that numbers the finding tables; pin them to the template's
    # 7, 8, 9, 10 (spec: retain provisionally, CISD to confirm) instead of renumbering with the finding count.
    closing = [stop]
    nxt = E.next_heading(stop, max_level=1)
    while nxt is not None:
        closing.append(nxt)
        nxt = E.next_heading(nxt, max_level=1)
    E.restart_list_for(doc, closing, 7)

    last = h1
    if not fs:
        msg = ("No vulnerabilities were identified during the penetration testing activity."
               if st["metadata"].get("test_completed") is True else
               "Pending: no confirmed findings have been recorded (testing results not yet provided).")
        last = E.insert_after(last, E.new_para_like(proto_p, msg))
    store = get_store()
    for f in fs:
        h = E.clone(proto_h2)
        E.set_para_text(h, f["name"])
        last = E.insert_after(last, h)
        tb = E.clone(proto_tbl)
        _fill_finding_table(tb, f, c)
        last = E.insert_after(last, tb)
        for a in _evidence_assets(st, f):
            try:
                data = store.read_bytes(a["path"])
            except Exception as e:  # noqa: BLE001
                issues.append(f"Screenshot {a['asset_id']} for finding {f['number']} could not be read: {e}")
                continue
            last = E.insert_after(last, E.new_para_like(proto_p, ""))
            last = E.insert_after(last, E.picture_paragraph(doc, data, width_in=6.0, template_p=proto_p))
            cap = (a.get("caption") or "").strip() or (c.pending if c.mode == "draft" else "")
            last = E.insert_after(last, E.new_para_like(proto_p, cap, italic=True))
        last = E.insert_after(last, E.clone(proto_pb))


def _fill_finding_table(tb, f, c):
    fields = f.get("fields", {})

    def fv(k):
        return (fields.get(k) or {}).get("value")
    for tr in E.rows(tb):
        cs = E.cells(tr)
        if len(cs) < 2:
            continue
        label = E.cell_text(cs[0]).strip().lower()
        cell = cs[1]
        if label.startswith("vulnerability name"):
            # the template auto-numbers this cell (1., 2., ...) in report order; add the number only if it doesn't
            numbered = bool(cell.xpath(".//w:pPr/w:numPr"))
            E.set_cell(cell, f["name"] if numbered else f"{f['number']}. {f['name']}")
        elif label.startswith("description"):
            E.set_cell(cell, fv("description") or c.pending)
        elif label.startswith("impact statement"):
            E.set_cell(cell, fv("impact_statement") or c.pending)
        elif label.startswith("owasp"):
            code = fv("owasp")
            txt = OWASP_2021.get(code) if code else None
            if txt and c.mode == "draft" and (fields.get("owasp") or {}).get("status") == "proposed":
                txt += " (proposed)"
            E.set_cell(cell, txt or c.pending)
        elif label.startswith("severity"):
            E.set_cell(cell, _rating_text(f, "severity", c))
        elif label.startswith("impact"):
            E.set_cell(cell, _rating_text(f, "impact", c))
        elif label.startswith("likelihood"):
            E.set_cell(cell, _rating_text(f, "likelihood", c))
        elif label.startswith("recommendation"):
            E.set_cell(cell, fv("recommendation") or c.pending)


def _tools(doc, c):
    h = E.find_heading(doc, "Appendix – 2")
    example = E.find_paragraph(doc, "Burp Proxy is a tool", start=h)
    tools = c.st.get("pt", {}).get("tools", [])
    if c.mode == "reviewed":
        tools = [t for t in tools if t.get("status") == "confirmed"]
    lines = []
    for t in tools:
        nm = t["name"] + (f" {t['version']}" if t.get("version") else "")
        desc = (t.get("description") or "").strip()
        s = f"{nm}: {desc}" if desc else nm
        if c.mode == "draft" and t.get("status") != "confirmed":
            s += " (pending tester confirmation)"
        lines.append(s)
    if not lines:
        lines = ["Pending review: the tools used in this test have not been confirmed by the tester."
                 if c.mode == "draft" else ""]
    E.set_para_text(example, lines[0])
    E.insert_paras_after(example, example, lines[1:])


def _signoffs(doc, c):
    md = c.st["metadata"]
    t = _table_after(doc, "Stakeholders Signoffs", "stake holders", "signoff")
    so = md.get("signoffs", {})
    for tr in E.rows(t)[1:]:
        cs = E.cells(tr)
        key = SIGNOFF_ROWS.get(E.cell_text(cs[0]).strip().lower())
        if not key:
            continue
        rec = so.get(key) or {}
        E.set_cell(cs[1], rec.get("name") or c.pending)
        # an assigned name is not a signoff: only a recorded approval is printed
        E.set_cell(cs[2], rec.get("signoff") if rec.get("recorded_by") else "")
        E.set_cell(cs[3], rec.get("comments") or "")
