"""
ISRA Word export: populates a clean copy of the approved ISRA template
(TEMPLATE_APPLICATION_Information_Security_Risk_Assessment_Report_V0.1.docx).
"""
import re

from docx.oxml.ns import qn

from .. import docx_engine as E
from ..config import DETAIL_SEVERITY_LABEL, SETTINGS
from ..storage import find_template, get_store
from ..util import similarity, to_yesno
from .answers import eff, users
from .catalogue import CONTROL_SECTIONS, CONTROLS, PROCESS_MATRIX_COLUMNS, QA_ITEMS, STAKEHOLDER_ROLES
from .rules import answer_display, pci_status

APP_ROWS = {1: "APP_NAME", 2: "APP_DESC", 3: "APP_OWNER_GROUP", 4: "APP_PROD_URL", 5: "APP_DRC_URL", 6: "APP_UAT_URL",
            7: "APP_VERSION", 8: "APP_VENDOR", 9: "APP_VENDOR_SUPPORT", 10: "APP_INTERFACES", 13: "APP_BUILD",
            14: "APP_ACCESS", 15: "APP_ACCESS_MGMT", 17: "APP_CONFIDENTIALITY", 18: "APP_INTEGRITY", 19: "APP_USERS",
            20: "APP_WEBSERVER", 21: "APP_LANGUAGE", 22: "APP_MIDDLEWARE", 23: "APP_BIA"}
VALUATION_ROWS = {"application access": "app_access", "financial or non-financial": "financial",
                  "number of users/customers": "users", "confidentiality": "confidentiality", "integrity": "integrity",
                  "criticality rating as per bcm bia": "availability", "transactional": "transactional", "pci": "pci"}
SYMBOL = {"implemented": "✔", "not_implemented": "✘", "not_applicable": "N/A"}


# ---------------------------------------------------------------------------
# gates
# ---------------------------------------------------------------------------
def export_gates(st):
    issues = []

    def add(level, msg):
        issues.append({"level": level, "message": msg})

    val = st.get("valuation") or {}
    if not st.get("controls"):
        add("block", "Rules have not been run (no control evaluation).")
    if val.get("criticality_status") != "final":
        add("block", "Application criticality is pending: " + (val.get("explanation") or "inputs unknown"))
    for qid, a in st.get("answers", {}).items():
        if a.get("status") == "conflict" and not a.get("overridden"):
            add("block", f"Conflicting evidence unresolved for {qid}.")
    for cid, c in st.get("controls", {}).items():
        if c["applicability"] == "pending":
            add("block", f"Applicability of {cid} is pending ({c['applicability_reason']}).")
        elif c["applicability"] == "applicable" and c["validation"] == "pending":
            add("block", f"CISD validation of {cid} is pending ({c['validation_reason']}).")
        elif c.get("source") == "llm3_proposal":
            add("block", f"{cid} validation is an LLM proposal - analyst confirmation required.")
    for f in st.get("findings", []):
        if f["review_status"] == "pending_review":
            add("block", f"Finding {f['finding_id']} '{f['title']}' is pending review.")
        if f.get("stale") and f["review_status"] != "rejected":
            add("block", f"Finding {f['finding_id']} has a stale basis: {f.get('stale_reason')}")
    for cid in st.get("uncovered_controls", []):
        add("block", f"Non-Compliant control {cid} has no reviewed finding.")
    qa = st.get("metadata", {}).get("qa", {})
    missing_qa = [i for i in QA_ITEMS if (qa.get(i) or {}).get("status") != "Reviewed"]
    if missing_qa:
        add("block", "QA checklist items not reviewed: " + ", ".join(missing_qa))
    if not st["metadata"].get("report_date"):
        add("block", "Report issue date is not set.")
    from .catalogue import APP_FIELDS
    for f in APP_FIELDS:
        if f["row"] and eff(st, f["id"]) is None:
            add("warn", f"Application information '{f['label']}' is unknown (will print 'Not Provided').")
    if not any(a.get("purpose") in ("application_diagram", "network_diagram") for a in st.get("assets", [])):
        add("warn", "No architecture/network diagram assigned (section 2.8 will state 'Not provided').")
    if not any(d["role"] == "va_report" and not d.get("removed") for d in st["documents"]):
        add("warn", "No VA report uploaded: section 2.15 will state the report was not provided (not zero).")
    if not st["metadata"].get("doc_reference"):
        add("warn", "Document reference number not set (header keeps a pending marker).")
    return issues


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
class Ctx:
    def __init__(self, st, mode):
        self.st, self.mode = st, mode
        self.pending = "Pending review" if mode == "draft" else "Not Provided"

    def show(self, v):
        if v is None or v == "" or v == []:
            return self.pending
        if isinstance(v, list):
            return ", ".join(str(x.get("name") if isinstance(x, dict) else x) for x in v)
        if isinstance(v, dict):
            return "; ".join(f"{k.replace('_', ' ').title()}: {x}" for k, x in v.items() if x not in (None, ""))
        return str(v)


def _template_bytes(path_key, local_override=None):
    if local_override:
        return open(local_override, "rb").read()
    return get_store().read_bytes(find_template("isra") or SETTINGS[path_key])


def _table_with_header(doc, *needles):
    for tbl in E.body(doc).iter(qn("w:tbl")):
        r0 = E.rows(tbl)[0]
        txt = " | ".join(E.cell_text(c) for c in E.cells(r0)).lower()
        if all(n.lower() in txt for n in needles):
            return tbl
    raise KeyError(f"table with header {needles} not found")


def _docs(st, role):
    return [d for d in st["documents"] if d["role"] == role and not d.get("removed")]


def _doc_refs(st, role):
    return [f"{d['filename']} (document {d['document_id']}, SHA-256 {d['sha256'][:12]}...)" for d in _docs(st, role)]


def counted_findings(st, mode):
    fs = [f for f in st.get("findings", []) if f["review_status"] != "rejected"]
    if mode == "reviewed":
        fs = [f for f in fs if f["review_status"] == "approved"]
    order = {"Very High": 0, "High": 1, "Medium": 2, "Low": 3, "Very Low": 4, None: 5}
    return sorted(fs, key=lambda f: (order.get(f.get("severity"), 5), f["finding_id"]))


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def build_report(st, mode, template_path=None):
    issues = []
    doc = E.load(_template_bytes("isra_template_path", template_path))
    c = Ctx(st, mode)
    name = eff(st, "APP_NAME") or (st["name"] if mode == "draft" else None) or "[Application name pending]"
    md = st["metadata"]

    # --- global substitutions (body, cover text boxes, headers, footers) ---
    E.replace_everywhere(doc, r"<\s*Application Name\s*>", name)
    date = md.get("report_date") or ("[Report date pending]" if mode == "draft" else "")
    E.replace_everywhere(doc, r"Date:\s*\d{1,2}\s+\w+,?\s+\d{4}", f"Date: {date}")
    ref = md.get("doc_reference") or "BSF/ISMS/IRA/[reference pending]"
    E.replace_everywhere(doc, r"BSF/ISMS/IRA/\s*\d{4}\s*/\s*\d+", ref)

    _doc_control(doc, c, name)
    _executive(doc, c, name)
    _application(doc, c, name)
    _processes(doc, c, name)
    _architecture(doc, c, issues)
    _controls(doc, c)
    _testing(doc, c)
    _findings(doc, c)
    _qa_appendix_signoff(doc, c)
    if mode == "draft":
        h = E.find_heading(doc, "Executive Summary")
        tpl = h.getnext()
        while tpl is not None and (tpl.tag != qn("w:p") or not E.para_text(tpl).strip()):
            tpl = tpl.getnext()
        banner = E.new_para_like(tpl, f"DRAFT - generated from assessment revision {st['revision']}. Items marked "
                                      f"'Pending review' are not yet verified; this draft is not approved.",
                                 bold=True, color="C00000")
        h.addprevious(banner)
    E.sync_toc(doc)
    E.request_field_update(doc)
    return E.save(doc), issues


def _doc_control(doc, c, name):
    md = c.st["metadata"]
    t = _table_with_header(doc, "document title")
    E.set_cell(E.cells(E.rows(t)[0])[1], f"Information Security Risk Assessment of {name}")
    if md.get("doc_reference"):
        pass
    hist = _table_with_header(doc, "description", "author", "reviewer")
    rows = md.get("doc_history") or [{}]

    def set_hist(cs, d, i):
        vals = [str(i + 1) if d else "", d.get("date", ""), d.get("version", ""), d.get("description", ""),
                d.get("author", ""), d.get("reviewer", "")]
        for tc, v in zip(cs, vals):
            E.set_cell(tc, v)
    E.fill_rows(hist, E.rows(hist)[1], rows, set_hist)
    rev = _table_with_header(doc, "reviewer", "remarks")
    rrows = md.get("review_history") or [{}]

    def set_rev(cs, d, i):
        vals = [str(i + 1) if d else "", d.get("date", ""), d.get("version", ""), d.get("reviewer", ""), d.get("remarks", "")]
        for tc, v in zip(cs, vals):
            E.set_cell(tc, v)
    E.fill_rows(rev, E.rows(rev)[1], rrows, set_rev)


def _executive(doc, c, name):
    st = c.st
    # 1.1 document references: replace MOM placeholders with actual reviewed material
    first = E.find_paragraph(doc, "MOM “Annual Risk Assessment")
    if first is None:
        first = E.find_paragraph(doc, "Annual Risk Assessment")
    if first is not None:
        tpl = E.clone(first)
        nxt = first.getnext()
        for _ in range(2):  # "(MOM)" and "<Attache MoM...>"
            if nxt is not None and ("MOM" in E.para_text(nxt) or "MoM" in E.para_text(nxt)):
                n2 = nxt.getnext()
                E.remove(nxt)
                nxt = n2
        items = [f"MOM: {r}" for r in _doc_refs(st, "meeting_minutes")]
        items += [f"BRD / specification: {r}" for r in _doc_refs(st, "brd")]
        items += [f"Other reviewed evidence: {r}" for r in _doc_refs(st, "other")]
        if not items:
            items = ["Kick-off meeting minutes (MOM): " + ("pending - not supplied" if c.mode == "draft" else "not provided")]
        E.insert_paras_after(first, tpl, items)
        E.remove(first)


def _application(doc, c, name):
    st = c.st
    # 2.1 Introduction: replace SMS example with evidence-grounded narrative
    h = E.find_heading(doc, "Introduction to Application")
    h_next = E.find_heading(doc, "Application Information", start=h)
    region = E.siblings_between(h, h_next)
    tpl_p = next(x for x in region if x.tag == qn("w:p") and (E.style_of(x) in (None, "Normal")) and E.para_text(x).strip())
    tpl_p = E.clone(tpl_p)
    for x in region:
        if x.tag == qn("w:p") and E.is_pagebreak(x):
            continue
        E.remove(x)
    intro = eff(st, "INTRO") or eff(st, "APP_DESC")
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n", str(intro or "")) if p.strip()] or [c.pending]
    E.insert_paras_after(h, tpl_p, paras)

    # 2.2 application information table
    tbl = E.next_table(h_next)
    current, groups = None, {}
    for tr in E.rows(tbl)[2:]:
        cs = E.cells(tr)
        num = E.cell_text(cs[0]).strip()
        if num.isdigit():
            current = int(num)
        groups.setdefault(current, []).append(tr)
    for num, qid in APP_ROWS.items():
        tr = groups.get(num, [None])[0]
        if tr is None:
            continue
        cs = E.cells(tr)
        v = eff(st, qid)
        if qid == "APP_USERS":
            u = users(st)
            parts = [f"{k.title()}: {u[k]}" for k in ("internal", "external", "total") if u[k]]
            v = "; ".join(parts) or None
        if qid in ("APP_INTEGRITY",) and v:
            v = f"{v} Integrity"
        E.set_cell(cs[2], c.show(v))
        for extra in groups.get(num, [])[1:]:
            E.set_cell(E.cells(extra)[-1], "")
    # 11 intended users (checkboxes)
    intended = [str(x).lower() for x in (eff(st, "APP_INTENDED_USERS") or [])]
    for tr in groups.get(11, []):
        cs = E.cells(tr)
        label = E.cell_text(cs[-2]).lower()
        hit = any(similarity(label, x) >= 0.5 or label.split("/")[0].strip() in x for x in intended)
        for sdt in E.checkboxes(cs[-1]):
            E.set_checkbox(sdt, hit)
    # 12 card data
    rows12 = groups.get(12, [])
    if rows12:
        pci, flags = pci_status(st)
        if flags:
            txt = "; ".join(f"{k.title()}: {v or 'Unknown'}" for k, v in flags.items())
        else:
            txt = c.pending
        E.set_cell(E.cells(rows12[0])[-1], txt)
        if len(rows12) > 1:
            E.set_cell(E.cells(rows12[1])[-1], f"PCI status: {pci or c.pending}")
    # 16 nature (checkboxes)
    fin = eff(st, "APP_FINANCIAL")
    tra = eff(st, "APP_TRANSACTIONAL")
    for tr in groups.get(16, []):
        cs = E.cells(tr)
        label = E.cell_text(cs[-2]).lower()
        if label.startswith("financial"):
            val = (str(fin) == "Financial") if fin else None
        elif label.startswith("transactional"):
            val = (str(tra) == "Transactional") if tra else None
        else:
            val = (str(fin) == "Non-Financial" and str(tra) == "Non-Transactional") if (fin and tra) else None
        for sdt in E.checkboxes(cs[-1]):
            E.set_checkbox(sdt, bool(val))

    # servers
    srv = E.next_table(tbl)
    for p in E.rows(srv)[0].iter(qn("w:p")):  # drop the red author instruction under the title
        if "Please mention details" in E.para_text(p):
            for r in [r for r in p.iter(qn("w:r")) if "".join(r.itertext()).strip()]:
                if "Applications Servers" not in "".join(r.itertext()):
                    r.getparent().remove(r)
    servers = [s for s in (eff(st, "SERVERS") or []) if isinstance(s, dict)]
    data = servers or [None]

    def set_srv(cs, s, i):
        if s is None:
            vals = ["1", c.pending, "", "", "", "", ""]
        else:
            env = " ".join(x for x in (s.get("environment"), f"({s.get('role')})" if s.get("role") else None) if x)
            vals = [str(i + 1), s.get("ip") or "", s.get("hostname") or "", s.get("os") or "", s.get("db_schema") or "",
                    s.get("db_version") or "", env]
        for tc, v in zip(cs, vals):
            E.set_cell(tc, v)
    E.fill_rows(srv, E.rows(srv)[2], data, set_srv)

    # 2.3 stakeholders
    h = E.find_heading(doc, "Stakeholders Information")
    t = E.next_table(h)
    sh = eff(st, "STAKEHOLDERS") or {}
    labels = {lbl.lower(): key for key, lbl in STAKEHOLDER_ROLES}
    for i, tr in enumerate(E.rows(t)[1:], start=1):
        cs = E.cells(tr)
        key = labels.get(E.cell_text(cs[1]).lower())
        person = sh.get(key) or {} if key else {}
        E.set_cell(cs[0], str(i))
        E.set_cell(cs[2], person.get("name") or c.pending)
        E.set_cell(cs[3], person.get("business_area") or "")

    # 2.4 data classification
    h = E.find_heading(doc, "Data Classification")
    t = E.next_table(h)
    cols = [E.cell_text(x).lower() for x in E.cells(E.rows(t)[0])]
    elements = [d for d in (eff(st, "DATA_ELEMENTS") or []) if isinstance(d, dict)]
    by_cat = {"customer": {}, "staff": {}, "other": {}}
    for d in elements:
        cat = str(d.get("category") or "other").lower()
        cat = cat if cat in by_cat else "other"
        cls = str(d.get("classification") or "").lower().replace(" use", "")
        by_cat[cat].setdefault(cls or "unclassified", []).append(d.get("data_element"))
    row_tpl = E.rows(t)[1]
    if by_cat["other"]:
        extra = E.clone(row_tpl)
        t.append(extra)
        E.set_cell(E.cells(extra)[0], "Other Information")
    for tr in E.rows(t)[1:]:
        cs = E.cells(tr)
        lab = E.cell_text(cs[0]).lower()
        cat = "customer" if lab.startswith("customer") else "staff" if lab.startswith("staff") else "other"
        for ci, col in enumerate(cols[1:], start=1):
            vals = by_cat[cat].get(col.replace(" use", ""), [])
            E.set_cell(cs[ci], ", ".join(x for x in vals if x))
        unc = by_cat[cat].get("unclassified")
        if unc and c.mode == "draft":
            E.set_cell(cs[1], (E.cell_text(cs[1]) + "\n" if E.cell_text(cs[1]) else "") +
                       "Classification pending: " + ", ".join(x for x in unc if x))
    if not elements:
        E.set_cell(E.cells(E.rows(t)[1])[1], c.pending)

    # 2.5 valuation
    h = E.find_heading(doc, "Application Security Valuation")
    t = E.next_table(h)
    val = st.get("valuation") or {}
    params = {p["key"]: p for p in val.get("params", [])}
    for i, tr in enumerate(E.rows(t)[1:]):
        cs = E.cells(tr)
        key = VALUATION_ROWS.get(E.cell_text(cs[0]).lower())
        p = params.get(key)
        if p:
            E.set_cell(cs[1], c.show(p["value"]))
            E.set_cell(cs[2], str(p["rating"]) if p["rating"] is not None else (
                f"Pending ({p['range'][0]}-{p['range'][1]})" if c.mode == "draft" else c.pending))
        if i == 0:
            av = val.get("asset_value")
            E.set_cell(cs[3], str(av) if av is not None else (
                f"Pending ({val.get('asset_range', ['?', '?'])[0]}-{val.get('asset_range', ['?', '?'])[1]})"))
            E.set_cell(cs[4], val.get("criticality") or "Pending")


def _processes(doc, c, name):
    st = c.st
    h = E.find_heading(doc, "Application Business Process Review")
    matrix_h = E.find_heading(doc, "Security Controls for Critical Business Processes", start=h)
    region = E.siblings_between(h, matrix_h)
    normal_tpl = E.clone(next(x for x in region if x.tag == qn("w:p") and E.style_of(x) in (None, "Normal") and E.para_text(x).strip()))
    bullet_tpl = E.clone(next(x for x in region if x.tag == qn("w:p") and (E.style_of(x) or "").lower().startswith("list")))
    h3_tpl = E.clone(next(x for x in region if x.tag == qn("w:p") and (E.style_of(x) or "").lower() == "heading3"))
    for x in region:
        E.remove(x)
    procs = [p for p in (eff(st, "PROCESSES") or []) if isinstance(p, dict) and p.get("name")]
    last = E.insert_after(h, E.new_para_like(normal_tpl, (
        f"This section describes the business processes of {name} reviewed during the assessment, the controls "
        f"implemented for each process and, separately, controls that are only planned.") if procs else c.pending))
    for p in procs:
        last = E.insert_after(last, E.new_para_like(h3_tpl, p["name"]))
        intro = " ".join(x for x in (p.get("purpose"), f"Actors: {p['actors']}." if p.get("actors") else None) if x)
        if intro:
            last = E.insert_after(last, E.new_para_like(normal_tpl, intro))
        last = E.insert_paras_after(last, bullet_tpl, [s for s in p.get("steps") or [] if s])
        if p.get("controls_implemented"):
            last = E.insert_after(last, E.new_para_like(normal_tpl, "Controls Implemented:", bold=True))
            last = E.insert_paras_after(last, bullet_tpl, p["controls_implemented"])
        if p.get("controls_planned"):
            last = E.insert_after(last, E.new_para_like(normal_tpl, "Planned Controls (not yet implemented):", bold=True))
            last = E.insert_paras_after(last, bullet_tpl, p["controls_planned"])
    t = E.next_table(matrix_h)

    def set_m(cs, p, i):
        E.set_cell(cs[0], str(i + 1))
        E.set_cell(cs[1], p["name"] if p else c.pending)
        for ci, (key, _) in enumerate(PROCESS_MATRIX_COLUMNS, start=2):
            state = ((p or {}).get("matrix") or {}).get(key)
            sym = SYMBOL.get(state, "")
            if not sym and c.mode == "draft" and p:
                sym = "?"
            E.set_cell(cs[ci], sym)
    E.fill_rows(t, E.rows(t)[1], procs or [None], set_m)
    if c.mode == "draft":
        note = E.new_para_like(normal_tpl, "Legend (draft): ✔ implemented, ✘ not implemented, N/A not applicable, "
                                           "? unknown / pending evidence.", italic=True)
        E.insert_after(t, note)

    # 2.7 technical review bullets
    h = E.find_heading(doc, "Application Technical Review")
    nxt = E.next_heading(h, 2)
    region = E.siblings_between(h, nxt)
    bullets = [x for x in region if x.tag == qn("w:p") and (E.style_of(x) or "").lower().startswith("list")]
    if bullets:
        tpl = E.clone(bullets[0])
        anchor = bullets[0].getprevious()
        for b in bullets:
            E.remove(b)
        obs = [o for o in (eff(st, "TECH_OBS") or []) if isinstance(o, dict) and o.get("statement")]
        E.insert_paras_after(anchor, tpl, [o["statement"] for o in obs] or [c.pending])


def _architecture(doc, c, issues):
    st = c.st
    store = get_store()
    for heading, purpose, role in (("Application Architecture Diagram", "application_diagram", "application_diagram"),
                                   ("Network Architecture Diagram", "network_diagram", "network_diagram")):
        h = E.find_heading(doc, heading)
        ph = h.getnext()
        while ph is not None and "attach" not in E.para_text(ph).lower():
            ph = ph.getnext()
            if ph is not None and (E.style_of(ph) or "").lower().startswith("heading"):
                ph = None
                break
        role_docs = {d["document_id"] for d in _docs(st, role)}
        assets = [a for a in st["assets"] if a.get("purpose") == purpose or a.get("document_id") in role_docs]
        anchor = ph if ph is not None else h
        if assets:
            last = anchor
            for a in assets:
                try:
                    pic = E.picture_paragraph(doc, store.read_bytes(a["path"]), template_p=anchor)
                    last = E.insert_after(last, pic)
                    if a.get("caption"):
                        last = E.insert_after(last, E.new_para_like(anchor, a["caption"], italic=True))
                except Exception as e:  # unsupported image format
                    issues.append({"level": "warn", "message": f"Diagram {a['asset_id']} could not be inserted: {e}"})
            if ph is not None:
                E.remove(ph)
        elif ph is not None:
            E.set_para_text(ph, "Pending evidence: diagram not supplied." if c.mode == "draft" else "Not provided.")


def _controls(doc, c):
    st = c.st
    for sec, info in CONTROL_SECTIONS.items():
        h = E.find_heading(doc, info["title"])
        t = E.next_table(h)
        ctrls = [x for x in CONTROLS if x["section"] == sec]
        data_rows = E.rows(t)[2:]
        for i, (tr, ctl) in enumerate(zip(data_rows, ctrls)):
            cs = E.cells(tr)
            r = st.get("controls", {}).get(ctl["id"], {})
            E.set_cell(cs[0], str(i + 1))
            E.set_cell(cs[2], answer_display(st, ctl["id"]) or c.pending)
            v = r.get("validation")
            if v == "pending" or v is None:
                v = "Pending review" if c.mode == "draft" else ""
            elif r.get("source") == "llm3_proposal" and c.mode == "draft":
                v = f"{v} (proposed)"
            E.set_cell(cs[3], v)
    # source code report placeholder
    ph = E.find_paragraph(doc, "<Attach Source Code Review report>")
    if ph is not None:
        refs = _doc_refs(st, "source_code_certificate")
        E.set_para_text(ph, ("Source code review evidence: " + "; ".join(refs)) if refs else
                        ("Pending evidence: source code review report not supplied." if c.mode == "draft" else "Not provided."))


def _testing(doc, c):
    st = c.st
    h = E.find_heading(doc, "VA & Configuration Scan Summary")
    t = E.next_table(h)
    va = eff(st, "VA_SUMMARY") if isinstance(eff(st, "VA_SUMMARY"), dict) else None
    has_doc = bool(_docs(st, "va_report"))
    for tr in E.rows(t)[1:]:
        cs = E.cells(tr)
        key = E.cell_text(cs[0]).lower()
        if va and va.get("report_available") and va.get(key) is not None:
            E.set_cell(cs[1], str(va.get(key)))
        else:
            E.set_cell(cs[1], "Report not provided" if not has_doc else c.pending)
    ph = E.find_paragraph(doc, "<VA Scan report>")
    if ph is not None:
        refs = _doc_refs(st, "va_report")
        unit = f" Counting unit: {va.get('counting_unit')}." if va and va.get("counting_unit") else ""
        E.set_para_text(ph, ("VA scan report: " + "; ".join(refs) + unit) if refs else "VA scan report not provided.")
    ph = E.find_paragraph(doc, "<Attach the report here>")
    if ph is not None:
        refs = _doc_refs(st, "pt_report")
        E.set_para_text(ph, ("Penetration testing report: " + "; ".join(refs)) if refs else
                        ("Pending evidence: penetration testing report not supplied." if c.mode == "draft" else "Not provided."))
    h = E.find_heading(doc, "Summary of Penetration Testing Findings")
    t = E.next_table(h)
    pts = [p for p in (eff(st, "PT_FINDINGS") or []) if isinstance(p, dict) and p.get("name")]

    def set_pt(cs, p, i):
        if p is None:
            E.set_cell(cs[0], "")
            E.set_cell(cs[1], "No penetration testing findings provided" if _docs(st, "pt_report") else "Penetration testing report not provided")
            for tc in cs[2:]:
                E.set_cell(tc, "")
            return
        E.set_cell(cs[0], str(i + 1))
        E.set_cell(cs[1], p["name"])
        E.severity_cell(cs[2], p.get("severity"), p.get("severity") or c.pending, neutral_fill="CCD4D6")
        E.set_cell(cs[3], p.get("impact") or c.pending)
        E.set_cell(cs[4], p.get("likelihood") or c.pending)
        E.set_cell(cs[5], p.get("new_existing") or c.pending)
    E.fill_rows(t, E.rows(t)[1], pts or [None], set_pt)


def _findings(doc, c):
    st = c.st
    fs = counted_findings(st, c.mode)
    counts = {k: 0 for k in ("Very High", "High", "Medium", "Low", "Very Low")}
    unrated = 0
    for f in fs:
        if f.get("severity") in counts:
            counts[f["severity"]] += 1
        else:
            unrated += 1
    h1 = E.find_heading(doc, "Application Risk Assessment Findings")
    p = E.find_paragraph(doc, "We have identified", start=h1)
    parts = [f"{n} {k}" for k, n in counts.items() if n]
    total = len(fs)
    if total:
        sentence = f"We have identified {total} risk{'s' if total != 1 else ''} during the risk assessment activity"
        sentence += (": " + ", ".join(parts) + ".") if parts else "."
        if unrated:
            sentence += f" {unrated} finding(s) are pending an Impact/Likelihood rating."
    else:
        sentence = "No risks have been identified during the risk assessment activity." if c.mode == "reviewed" else \
            "No risk findings have been drafted yet (pending assessment)."
    if p is not None:
        E.set_para_text(p, sentence)
    t = E.next_table(p if p is not None else h1)
    cs = E.cells(E.rows(t)[1])
    vals = [total, counts["Very High"], counts["High"], counts["Medium"], counts["Low"]]
    for tc, v in zip(cs, vals):
        E.set_cell(tc, str(v))
    E.update_first_chart(doc, ["Critical", "High", "Medium", "Low"],
                         [counts["Very High"], counts["High"], counts["Medium"], counts["Low"]])

    # 3.1 summary table
    h = E.find_heading(doc, "Summary of Risk Assessment Findings")
    t = E.next_table(h)

    def set_sum(cs, f, i):
        if f is None:
            E.set_cell(cs[1], "No risk findings")
            for tc in [cs[0]] + cs[2:]:
                E.set_cell(tc, "")
            return
        E.set_cell(cs[0], str(i + 1))
        E.set_cell(cs[1], f["title"])
        E.severity_cell(cs[2], f.get("severity"), f.get("severity") or c.pending, neutral_fill="CCD4D6")
        E.set_cell(cs[3], f.get("risk_area") or c.pending)
        E.set_cell(cs[4], f.get("impact_label") or c.pending)
        E.set_cell(cs[5], f.get("likelihood_label") or c.pending)
        ne = f.get("new_existing") or c.pending
        if f.get("new_existing") == "Existing" and f.get("existing_ref"):
            ne = f"Existing ({f['existing_ref']})"
        E.set_cell(cs[6], ne)
        E.set_cell(cs[7], f.get("workflow_status") or ("Open" if c.mode == "reviewed" else c.pending))
    E.fill_rows(t, E.rows(t)[1], fs or [None], set_sum)

    # 3.2 residual summary
    rr = st.get("residual_risks", [])
    num = {f["finding_id"]: i + 1 for i, f in enumerate(fs)}
    h = E.find_heading(doc, "Summary of Residual Risks")
    t = E.next_table(h)

    def set_rr(cs, r, i):
        if r is None:
            E.set_cell(cs[1], "No residual risks recorded")
            for tc in [cs[0]] + cs[2:]:
                E.set_cell(tc, "")
            return
        E.set_cell(cs[0], str(i + 1))
        E.set_cell(cs[1], r.get("title") or "")
        E.severity_cell(cs[2], r.get("severity"), r.get("severity") or c.pending, neutral_fill="CCD4D6")
        E.set_cell(cs[3], r.get("risk_area") or "")
        E.set_cell(cs[4], r.get("impact_label") or c.pending)
        E.set_cell(cs[5], r.get("likelihood_label") or c.pending)
        E.set_cell(cs[6], str(num.get(r["finding_id"], r["finding_id"])))
        E.set_cell(cs[7], r.get("comment") or "")
    E.fill_rows(t, E.rows(t)[1], rr or [None], set_rr)

    # 3.3 detailed findings: clone heading + table + page break per finding
    h = E.find_heading(doc, "Detailed Description of Risk Assessment Findings")
    h_res = E.find_heading(doc, "Detailed Description Residual Risks", start=h)
    region = E.siblings_between(h, h_res)
    h3 = next(x for x in region if x.tag == qn("w:p") and (E.style_of(x) or "").lower() == "heading3")
    tbl_tpl = E.clone(next(x for x in region if x.tag == qn("w:tbl") and region.index(x) > region.index(h3)))
    h3_tpl = E.clone(h3)
    pb_tpl = E.clone(next((x for x in region if E.is_pagebreak(x)), region[-1]))
    for x in region:
        E.remove(x)
    last = h
    for i, f in enumerate(fs):
        last = E.insert_after(last, E.new_para_like(h3_tpl, f["title"]))
        tb = E.clone(tbl_tpl)
        _fill_detail_table(tb, f, c)
        last = E.insert_after(last, tb)
        last = E.insert_after(last, E.clone(pb_tpl))
    if not fs:
        E.insert_after(h, E.clone(pb_tpl))
        E.insert_after(h, E.new_para_like(h3_tpl, "No risk findings"))

    # 3.4 residual detail
    h_rt = E.find_heading(doc, "Risk Treatment", start=h_res)
    region = E.siblings_between(h_res, h_rt)
    intro = next((x for x in region if x.tag == qn("w:p") and "residual" in E.para_text(x).lower()), None)
    item_tpl = next((x for x in region if x.tag == qn("w:p") and "issue detail" in E.para_text(x).lower()), None)
    rtbl = next((x for x in region if x.tag == qn("w:tbl")), None)
    item_tpl = E.clone(item_tpl) if item_tpl is not None else None
    rtbl_tpl = E.clone(rtbl) if rtbl is not None else None
    for x in region:
        if x is not intro:
            E.remove(x)
    last = intro if intro is not None else h_res
    if not rr:
        last = E.insert_after(last, E.new_para_like(intro if intro is not None else h_res,
                                                    "No residual risks have been recorded (requires implemented and verified mitigation)."))
    for r in rr:
        if item_tpl is not None:
            last = E.insert_after(last, E.new_para_like(item_tpl, r.get("title") or "Residual risk"))
        if rtbl_tpl is not None:
            tb = E.clone(rtbl_tpl)
            _fill_detail_table(tb, dict(r, new_existing=None), c, residual_ref=str(num.get(r["finding_id"], r["finding_id"])))
            last = E.insert_after(last, tb)


def _fill_detail_table(tb, f, c, residual_ref=None):
    for tr in E.rows(tb):
        cs = E.cells(tr)
        label = E.cell_text(cs[0]).lower()
        val_cell = cs[1] if len(cs) > 1 else None
        if val_cell is None:
            continue
        if label.startswith("risk description"):
            E.set_cell(val_cell, f.get("description") or c.pending)
        elif label.startswith("severity"):
            sev = f.get("severity")
            # The detail-table dropdown uses Section 4.1 wording (Critical/High/Medium/Low).
            E.set_cell(val_cell, DETAIL_SEVERITY_LABEL.get(sev, sev) if sev else c.pending)
        elif label.startswith("risk area"):
            E.set_cell(val_cell, f.get("risk_area") or c.pending)
        elif label.startswith("impact statement"):
            E.set_cell(val_cell, f.get("impact_statement") or c.pending)
        elif label.startswith("impact"):
            E.set_cell(val_cell, f["impact_label"] if f.get("impact") else c.pending)
        elif label.startswith("likelihood"):
            E.set_cell(val_cell, f["likelihood_label"] if f.get("likelihood") else c.pending)
        elif label.startswith("new/existing"):
            boxes = E.checkboxes(val_cell)
            ne = f.get("new_existing")
            if len(boxes) >= 2:
                E.set_checkbox(boxes[0], ne == "New")
                E.set_checkbox(boxes[1], ne == "Existing")
            for p in val_cell.findall(qn("w:p")):
                E.replace_in_paragraph(p, r"Rxx-xxx", f.get("existing_ref") or ("" if ne else "ref pending"))
        elif label.startswith("risk finding number"):
            E.set_cell(val_cell, residual_ref or "")
        elif label.startswith("recommendation"):
            E.set_cell(val_cell, f.get("recommendation") or c.pending)


def _qa_appendix_signoff(doc, c):
    st = c.st
    md = st["metadata"]
    h = E.find_heading(doc, "ISRA Report QA Checklist")
    t = E.next_table(h)
    qa = md.get("qa", {})
    for i, tr in enumerate(E.rows(t)[1:], start=1):
        cs = E.cells(tr)
        item = E.cell_text(cs[1])
        E.set_cell(cs[0], str(i))
        q = qa.get(item) or {}
        boxes = E.checkboxes(cs[2])
        reviewed = q.get("status") == "Reviewed"
        if boxes:
            for b in boxes:
                E.set_checkbox(b, reviewed)
        else:
            E.set_cell(cs[2], "Reviewed" if reviewed else "")
    for placeholder, role in (("<Attach Technical Questionnaire>", "technical_questionnaire"),
                              ("<Attach Business Questionnaire>", "business_questionnaire")):
        ph = E.find_paragraph(doc, placeholder)
        if ph is None:
            continue
        refs = _doc_refs(st, role)
        if refs:
            E.set_para_text(ph, refs[0] if len(refs) == 1 else refs[0])
            last = ph
            for r in refs[1:]:
                last = E.insert_after(last, E.new_para_like(ph, r))
        else:
            E.set_para_text(ph, "Pending: questionnaire not supplied." if c.mode == "draft" else "Not provided.")
    h = E.find_heading(doc, "Stakeholders Signoffs")
    t = E.next_table(h)
    sh = eff(st, "STAKEHOLDERS") or {}
    so = md.get("signoffs", {})
    mapping = {"application business owner": "business_owner", "application technical owner": "technical_owner",
               "cisd team": "cisd_rep"}
    for tr in E.rows(t)[1:]:
        cs = E.cells(tr)
        key = mapping.get(E.cell_text(cs[0]).lower())
        rec = so.get(key) or {}
        name = rec.get("name") or (sh.get(key) or {}).get("name")
        E.set_cell(cs[1], name or c.pending)
        E.set_cell(cs[2], rec.get("signoff") if rec.get("recorded_by") else "")
        E.set_cell(cs[3], rec.get("comments") or "")
    _ = to_yesno
