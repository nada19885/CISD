"""
Low-level helpers that populate the approved CISD Word templates IN PLACE.

The document is never rebuilt from Markdown: headers, footers, logos, cover text
boxes, styles, numbering, content controls (dropdowns / checkboxes), charts and
static methodology text are preserved. Dynamic regions are located by stable
labels (heading text, table header text), not by page numbers.
"""
import copy
import io
import random
import re

from .compat import python_docx

python_docx()  # fail fast with a clear message if the legacy 'docx' package shadows python-docx
from docx import Document  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402
from docx.shared import Inches  # noqa: E402
from lxml import etree  # noqa: E402

W14 = "http://schemas.microsoft.com/office/word/2010/wordml"
C_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

SEVERITY_FILL = {"Very High": "000000", "Critical": "000000", "High": "FF0000", "Medium": "FFC000",
                 "Low": "FFFF00", "Very Low": "92D050", "Info": "00B0F0"}
# font colours follow the approved legend (template methodology section), not the red "fill me" sample text
SEVERITY_FONT = {"Very High": "FFFFFF", "Critical": "FFFFFF", "High": "FFFFFF", "Medium": "000000", "Low": "000000",
                 "Very Low": "000000", "Info": "FFFFFF"}


# ---------------------------------------------------------------------------
# generic element helpers
# ---------------------------------------------------------------------------
def load(data):
    return Document(io.BytesIO(data))


R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def prune_orphan_media(doc):
    """Drops image relationships no longer referenced by the body, so example screenshots of the
    template (removed with their sections) are not shipped inside the generated package."""
    used = set()
    for el in doc.element.iter():
        for k, v in el.attrib.items():
            if k.startswith("{%s}" % R_NS):
                used.add(v)
    dropped = 0
    for rid, rel in list(doc.part.rels.items()):
        if rel.reltype.endswith("/image") and not rel.is_external and rid not in used:
            del doc.part.rels[rid]
            dropped += 1
    return dropped


def save(doc):
    prune_orphan_media(doc)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def body(doc):
    return doc.element.body


def text_of(el):
    return "".join(el.xpath(".//w:t/text()"))


def nearest_p(node):
    while node is not None and node.tag != qn("w:p"):
        node = node.getparent()
    return node


def own_texts(p):
    """w:t nodes that belong to this paragraph (not to nested text-box paragraphs)."""
    return [t for t in p.iter(qn("w:t")) if nearest_p(t) is p]


def para_text(p):
    return "".join(t.text or "" for t in own_texts(p))


def style_of(p):
    ppr = p.find(qn("w:pPr"))
    if ppr is not None and ppr.find(qn("w:pStyle")) is not None:
        return ppr.find(qn("w:pStyle")).get(qn("w:val"))
    return None


def strip_ids(el):
    """Removes ids/bookmarks that must stay unique when an element is cloned."""
    for b in el.xpath(".//w:bookmarkStart | .//w:bookmarkEnd"):
        b.getparent().remove(b)
    for node in el.iter():
        for att in list(node.attrib):
            if att in ("{%s}paraId" % W14, "{%s}textId" % W14):
                del node.attrib[att]
    for i in el.xpath(".//w:sdtPr/w:id"):
        i.set(qn("w:val"), str(random.randint(10 ** 8, 2 * 10 ** 9)))
    return el


def clone(el):
    return strip_ids(copy.deepcopy(el))


def insert_after(ref, new):
    ref.addnext(new)
    return new


def remove(el):
    if el is not None and el.getparent() is not None:
        el.getparent().remove(el)


def siblings_between(start, end):
    """Body-level siblings strictly between start and end (end may be None = until sectPr)."""
    out = []
    n = start.getnext()
    while n is not None and n is not end:
        if n.tag == qn("w:sectPr"):
            break
        out.append(n)
        n = n.getnext()
    return out


def find_heading(doc, text, styles=None, start=None):
    """First paragraph whose style is a heading and whose text starts with `text`."""
    started = start is None
    t0 = text.strip().lower()
    for el in body(doc).iterchildren():
        if not started:
            started = el is start
            continue
        if el.tag != qn("w:p"):
            continue
        st = (style_of(el) or "").lower()
        if not st.startswith("heading"):
            continue
        if styles and st not in [s.lower() for s in styles]:
            continue
        if para_text(el).strip().lower().startswith(t0):
            return el
    raise KeyError(f"heading '{text}' not found in template")


def next_heading(el, max_level=9):
    n = el.getnext()
    while n is not None:
        if n.tag == qn("w:p"):
            st = (style_of(n) or "").lower()
            m = re.match(r"heading(\d)", st)
            if m and int(m.group(1)) <= max_level:
                return n
        n = n.getnext()
    return None


def next_table(el, stop=None):
    n = el.getnext()
    while n is not None and n is not stop:
        if n.tag == qn("w:tbl"):
            return n
        n = n.getnext()
    raise KeyError("table not found after anchor")


def find_paragraph(doc, contains, start=None, stop=None):
    started = start is None
    for el in body(doc).iterchildren():
        if el is stop:
            break
        if not started:
            started = el is start
            continue
        if el.tag == qn("w:p") and contains.lower() in para_text(el).lower():
            return el
    return None


def is_pagebreak(el):
    return el.tag == qn("w:p") and bool(el.xpath(".//w:br[@w:type='page']")) and not para_text(el).strip()


# ---------------------------------------------------------------------------
# text replacement across runs (body, text boxes, headers, footers)
# ---------------------------------------------------------------------------
def replace_in_paragraph(p, pattern, repl):
    nodes = own_texts(p)
    if not nodes:
        return 0
    full = "".join(n.text or "" for n in nodes)
    matches = list(re.finditer(pattern, full))
    if not matches:
        return 0
    for m in reversed(matches):
        s, e = m.span()
        r = repl(m) if callable(repl) else repl
        pos, spans = 0, []
        for n in nodes:
            L = len(n.text or "")
            spans.append((pos, pos + L))
            pos += L
        first = True
        for n, (a, b) in zip(nodes, spans):
            if b <= s or a >= e:
                continue
            txt = n.text or ""
            ls, le = max(s - a, 0), min(e - a, len(txt))
            if first:
                n.text = txt[:ls] + r + txt[le:]
                first = False
            else:
                n.text = txt[:ls] + txt[le:]
            n.set(XML_SPACE, "preserve")
            run = n.getparent()
            rpr = run.find(qn("w:rPr")) if run is not None else None
            if rpr is not None:  # template "fill me" highlighting does not belong on generated values
                for x in rpr.findall(qn("w:highlight")):
                    rpr.remove(x)
    return len(matches)


def xml_parts(doc):
    parts = [doc.part]
    for p in doc.part.package.iter_parts():
        name = str(p.partname)
        if re.match(r"/word/(header|footer)\d*\.xml", name) and hasattr(p, "_element"):
            parts.append(p)
    return parts


def replace_everywhere(doc, pattern, repl):
    n = 0
    for part in xml_parts(doc):
        root = part._element if hasattr(part, "_element") else part.element
        for p in root.iter(qn("w:p")):
            n += replace_in_paragraph(p, pattern, repl)
    return n


# ---------------------------------------------------------------------------
# paragraphs
# ---------------------------------------------------------------------------
def _run_props(p):
    r = p.find(qn("w:r"))
    if r is None:
        for rr in p.iter(qn("w:r")):
            r = rr
            break
    if r is not None and r.find(qn("w:rPr")) is not None:
        return copy.deepcopy(r.find(qn("w:rPr")))
    ppr = p.find(qn("w:pPr"))
    if ppr is not None and ppr.find(qn("w:rPr")) is not None:
        rp = copy.deepcopy(ppr.find(qn("w:rPr")))
        rp.tag = qn("w:rPr")
        return rp
    return None


def make_run(text, rpr=None, bold=None, italic=None, color=None):
    r = etree.SubElement(etree.Element(qn("w:p")), qn("w:r"))
    r = copy.deepcopy(r)
    if rpr is not None:
        rp = copy.deepcopy(rpr)
        for x in rp.findall(qn("w:rStyle")):
            if x.get(qn("w:val")) in ("PlaceholderText",):
                rp.remove(x)
        for x in rp.findall(qn("w:highlight")):  # template "fill me" highlighting
            rp.remove(x)
        r.append(rp)
    rp = r.find(qn("w:rPr"))
    if any(v is not None for v in (bold, italic, color)):
        if rp is None:
            rp = etree.SubElement(r, qn("w:rPr"))
        if bold is not None:
            for x in rp.findall(qn("w:b")):
                rp.remove(x)
            if bold:
                etree.SubElement(rp, qn("w:b"))
        if italic:
            etree.SubElement(rp, qn("w:i"))
        if color:
            for x in rp.findall(qn("w:color")):
                rp.remove(x)
            c = etree.SubElement(rp, qn("w:color"))
            c.set(qn("w:val"), color)
    t = etree.SubElement(r, qn("w:t"))
    t.text = text
    t.set(XML_SPACE, "preserve")
    return r


def set_para_text(p, text, bold=None, italic=None, color=None, runs=None):
    """Replaces paragraph content keeping pPr and the first run's formatting.
    `runs` = list of (text, {"bold":..}) for mixed formatting."""
    rpr = _run_props(p)
    for ch in list(p):
        if ch.tag != qn("w:pPr"):
            p.remove(ch)
    if runs:
        for t, fmt in runs:
            p.append(make_run(t, rpr, **fmt))
    else:
        p.append(make_run(text or "", rpr, bold=bold, italic=italic, color=color))
    return p


def new_para_like(template_p, text, **fmt):
    p = clone(template_p)
    set_para_text(p, text, **fmt)
    return p


def insert_paras_after(anchor, template_p, texts, **fmt):
    last = anchor
    for t in texts:
        last = insert_after(last, new_para_like(template_p, t, **fmt))
    return last


# ---------------------------------------------------------------------------
# tables / cells / content controls
# ---------------------------------------------------------------------------
def rows(tbl):
    return tbl.findall(qn("w:tr"))


def cells(tr):
    """Cells of a row, including cells wrapped in cell-level content controls."""
    out = []
    for ch in tr:
        if ch.tag == qn("w:tc"):
            out.append(ch)
        elif ch.tag == qn("w:sdt"):
            sc = ch.find(qn("w:sdtContent"))
            if sc is not None:
                out.extend(sc.findall(qn("w:tc")))
    return out


def cell_text(tc):
    return " ".join(para_text(p) for p in tc.findall(qn("w:p"))).strip()


def _sdt_of_cell(tc):
    par = tc.getparent()
    if par is not None and par.tag == qn("w:sdtContent"):
        return par.getparent()
    inner = tc.findall(".//" + qn("w:sdt"))
    for s in inner:
        pr = s.find(qn("w:sdtPr"))
        if pr is not None and (pr.find(qn("w:dropDownList")) is not None or pr.find(qn("w:comboBox")) is not None
                               or pr.find(qn("w:date")) is not None):
            return s
    return None


def set_sdt_text(sdt, text):
    pr = sdt.find(qn("w:sdtPr"))
    for x in pr.findall(qn("w:showingPlcHdr")):
        pr.remove(x)
    lst = pr.find(qn("w:dropDownList"))
    if lst is None:
        lst = pr.find(qn("w:comboBox"))
    if lst is not None and text:
        items = [li.get(qn("w:displayText")) or li.get(qn("w:value")) for li in lst.findall(qn("w:listItem"))]
        if text not in items:
            li = etree.SubElement(lst, qn("w:listItem"))
            li.set(qn("w:displayText"), text)
            li.set(qn("w:value"), text)
    content = sdt.find(qn("w:sdtContent"))
    ts = content.findall(".//" + qn("w:t"))
    if not ts:
        ps = content.findall(".//" + qn("w:p"))
        target = ps[0] if ps else content
        target.append(make_run(text))
    else:
        ts[0].text = text
        ts[0].set(XML_SPACE, "preserve")
        for t in ts[1:]:
            t.text = ""
    for rs in content.iter(qn("w:rStyle")):
        if rs.get(qn("w:val")) == "PlaceholderText":
            rs.getparent().remove(rs)


def set_checkbox(sdt, checked):
    pr = sdt.find(qn("w:sdtPr"))
    cb = pr.find("{%s}checkbox" % W14)
    if cb is None:
        return False
    ch = cb.find("{%s}checked" % W14)
    ch.set("{%s}val" % W14, "1" if checked else "0")
    t = sdt.find(qn("w:sdtContent")).find(".//" + qn("w:t"))
    if t is not None:
        t.text = "☒" if checked else "☐"
    return True


def checkboxes(el):
    return [s for s in el.iter(qn("w:sdt")) if s.find(qn("w:sdtPr")).find("{%s}checkbox" % W14) is not None]


def set_cell(tc, text, bold=None, color=None, fill=None, font_color=None):
    """Sets a cell's text (multi-line -> multiple paragraphs) keeping cell/para formatting."""
    text = "" if text is None else str(text)
    if re.fullmatch(r"\d+\.?", text.strip()) and tc.xpath(".//w:pPr/w:numPr"):
        text = ""  # '#' column already auto-numbered by the template's list numbering
    if fill:
        set_fill(tc, fill)
    sdt = _sdt_of_cell(tc)
    if sdt is not None and not checkboxes(tc):
        set_sdt_text(sdt, text.replace("\n", "; "))
        if font_color:
            _color_runs(tc, font_color)
        return tc
    ps = tc.findall(qn("w:p"))
    first = ps[0]
    for extra in ps[1:]:
        tc.remove(extra)
    lines = text.split("\n")
    set_para_text(first, lines[0], bold=bold, color=color or font_color)
    last = first
    for ln in lines[1:]:
        np_ = clone(first)
        set_para_text(np_, ln, bold=bold, color=color or font_color)
        last.addnext(np_)
        last = np_
    return tc


def _color_runs(tc, color):
    for r in tc.iter(qn("w:r")):
        rp = r.find(qn("w:rPr"))
        if rp is None:
            rp = etree.SubElement(r, qn("w:rPr"))
            r.remove(rp)
            r.insert(0, rp)
        for x in rp.findall(qn("w:color")):
            rp.remove(x)
        c = etree.SubElement(rp, qn("w:color"))
        c.set(qn("w:val"), color)


def set_fill(tc, hexcolor):
    tcpr = tc.find(qn("w:tcPr"))
    if tcpr is None:
        tcpr = etree.SubElement(tc, qn("w:tcPr"))
        tc.remove(tcpr)
        tc.insert(0, tcpr)
    shd = tcpr.find(qn("w:shd"))
    if shd is None:
        shd = etree.SubElement(tcpr, qn("w:shd"))
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hexcolor)


def severity_cell(tc, sev, text=None, neutral_fill="FFFFFF"):
    """Colour-coded severity cell. An unknown severity gets a neutral fill so that a
    template's sample colour (e.g. black for Very High) never survives behind 'Pending'."""
    fill = SEVERITY_FILL.get(sev, neutral_fill)
    font = SEVERITY_FONT.get(sev, "000000")
    set_cell(tc, text if text is not None else (sev or ""), fill=fill, font_color=font)


def fill_rows(tbl, template_tr, data_rows, setter):
    """Removes rows after the template row's position, then clones template per data row.
    setter(cells_list, row_data, index)."""
    all_rows = rows(tbl)
    idx = all_rows.index(template_tr)
    tpl = copy.deepcopy(template_tr)
    for r in all_rows[idx:]:
        tbl.remove(r)
    for i, d in enumerate(data_rows):
        nr = strip_ids(copy.deepcopy(tpl))
        tbl.append(nr)
        if d is None:  # placeholder row: never leave template sample values behind
            for tc in cells(nr):
                if not checkboxes(tc):
                    set_cell(tc, "")
        setter(cells(nr), d, i)
    return tbl


# ---------------------------------------------------------------------------
# images
# ---------------------------------------------------------------------------
def picture_paragraph(doc, data, width_in=6.0, template_p=None):
    from docx.shared import Emu
    tmp = doc.add_paragraph()
    run = tmp.add_run()
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        w, h = im.size
        width = Inches(min(width_in, max(1.0, w / 96)))
        run.add_picture(io.BytesIO(data), width=width)
    except Exception:
        run.add_picture(io.BytesIO(data), width=Inches(width_in))
    p = tmp._p
    p.getparent().remove(p)
    if template_p is not None:
        ppr = template_p.find(qn("w:pPr"))
        if ppr is not None:
            p.insert(0, copy.deepcopy(ppr))
            for x in p.find(qn("w:pPr")).findall(qn("w:numPr")):
                x.getparent().remove(x)
    _ = Emu
    return p


# ---------------------------------------------------------------------------
# chart + fields
# ---------------------------------------------------------------------------
def update_first_chart(doc, categories, values, series_name=None):
    """Updates cached data of the first native chart and its embedded workbook."""
    for rel in doc.part.rels.values():
        if not rel.reltype.endswith("/chart"):
            continue
        part = rel.target_part
        root = etree.fromstring(part.blob)
        ns = {"c": C_NS}
        ser = root.find(".//c:ser", ns)
        if ser is None:
            return False
        cat = ser.find("c:cat", ns)
        cache = cat.find(".//c:strCache", ns) if cat is not None else None
        if cache is not None:
            for pt in cache.findall("c:pt", ns):
                cache.remove(pt)
            cache.find("c:ptCount", ns).set("val", str(len(categories)))
            for i, cname in enumerate(categories):
                pt = etree.SubElement(cache, "{%s}pt" % C_NS, idx=str(i))
                v = etree.SubElement(pt, "{%s}v" % C_NS)
                v.text = str(cname)
        valc = ser.find("c:val", ns).find(".//c:numCache", ns)
        for pt in valc.findall("c:pt", ns):
            valc.remove(pt)
        valc.find("c:ptCount", ns).set("val", str(len(values)))
        for i, n in enumerate(values):
            pt = etree.SubElement(valc, "{%s}pt" % C_NS, idx=str(i))
            v = etree.SubElement(pt, "{%s}v" % C_NS)
            v.text = str(n)
        # data labels / formula ranges
        last = len(values) + 1
        for f in ser.iter("{%s}f" % C_NS):
            f.text = re.sub(r"\$(\d+)$", f"${last}", f.text or "")
        # cached points ordering requires numCache before extLst etc. - already in place
        if series_name:
            tx = ser.find("c:tx//c:v", ns)
            if tx is not None:
                tx.text = series_name
        part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
        for r2 in part.rels.values():
            if "package" in r2.reltype or r2.target_ref.endswith(".xlsx"):
                try:
                    import openpyxl
                    wp = r2.target_part
                    wb = openpyxl.load_workbook(io.BytesIO(wp.blob))
                    ws = wb.worksheets[0]
                    for i, (cname, n) in enumerate(zip(categories, values), start=2):
                        ws.cell(row=i, column=1, value=cname)
                        ws.cell(row=i, column=2, value=n)
                    for j in range(len(values) + 2, len(values) + 8):
                        ws.cell(row=j, column=1, value=None)
                        ws.cell(row=j, column=2, value=None)
                    buf = io.BytesIO()
                    wb.save(buf)
                    wp._blob = buf.getvalue()
                except Exception:
                    pass
        return True
    return False


def restart_list_for(doc, paragraphs, start):
    """Gives `paragraphs` (sharing one list) their own numbering instance starting at `start`, so their
    displayed numbers no longer depend on how many items of the shared list precede them."""
    paragraphs = [p for p in paragraphs if p is not None and p.find(qn("w:pPr")) is not None
                  and p.find(qn("w:pPr")).find(qn("w:numPr")) is not None]
    if not paragraphs:
        return None
    numbering = doc.part.numbering_part.element
    num_id = paragraphs[0].find(qn("w:pPr")).find(qn("w:numPr")).find(qn("w:numId")).get(qn("w:val"))
    num = next(n for n in numbering.findall(qn("w:num")) if n.get(qn("w:numId")) == num_id)
    abstract = num.find(qn("w:abstractNumId")).get(qn("w:val"))
    new_id = str(max(int(n.get(qn("w:numId"))) for n in numbering.findall(qn("w:num"))) + 1)
    nn = etree.SubElement(numbering, qn("w:num"))
    nn.set(qn("w:numId"), new_id)
    etree.SubElement(nn, qn("w:abstractNumId")).set(qn("w:val"), abstract)
    lo = etree.SubElement(nn, qn("w:lvlOverride"))
    lo.set(qn("w:ilvl"), "0")
    etree.SubElement(lo, qn("w:startOverride")).set(qn("w:val"), str(start))
    for p in paragraphs:
        p.find(qn("w:pPr")).find(qn("w:numPr")).find(qn("w:numId")).set(qn("w:val"), new_id)
    return new_id


def _toc_level(p):
    m = re.match(r"toc\s*(\d)", (style_of(p) or "").lower())
    return int(m.group(1)) if m else None


def _heading_level(p):
    m = re.match(r"heading\s*(\d)", (style_of(p) or "").lower())
    return int(m.group(1)) if m else None


def _toc_core(p):
    """'2.6.1<tab>Title<tab>12' -> ('2.6.1', 'title')."""
    parts, cur = [], []
    for el in p.iter(qn("w:t"), qn("w:tab")):
        if el.tag == qn("w:tab"):
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(el.text or "")
    parts.append("".join(cur))
    parts = [x for x in parts if x.strip()]
    num = parts[0].strip() if len(parts) >= 3 else ""
    title = parts[1] if len(parts) >= 3 else (parts[0] if parts else "")
    return num, _norm_title(title)


def _norm_title(t):
    return re.sub(r"[\s:.]+$", "", re.sub(r"\s+", " ", t or "")).strip().lower()


def sync_toc(doc):
    """Keeps the cached Table of Contents consistent with the generated headings even if the reader
    declines Word's 'update fields' prompt: entries for removed example headings (sample findings,
    sample business processes) are deleted, entries for generated headings are added where the template
    listed that kind of heading, and decimal numbers are recomputed. Page numbers are left to Word."""
    items = list(body(doc).iterchildren())
    entries = [p for p in items if p.tag == qn("w:p") and _toc_level(p)]
    if not entries:
        return 0
    after = items[items.index(entries[-1]) + 1:]
    heads = [p for p in after if p.tag == qn("w:p") and _heading_level(p) and _heading_level(p) <= 3
             and para_text(p).strip()]
    counters, nums = [0, 0, 0], {}
    for h in heads:
        lv = _heading_level(h)
        counters[lv - 1] += 1
        for k in range(lv, 3):
            counters[k] = 0
        nums[id(h)] = ".".join(str(c) for c in counters[:lv])
    match, used, pos = {}, set(), 0
    for e in entries:
        _, title = _toc_core(e)
        for j in range(pos, len(heads)):
            if id(heads[j]) not in used and _norm_title(para_text(heads[j])) == title:
                match[id(e)] = heads[j]
                used.add(id(heads[j]))
                pos = j + 1
                break
    decimal = sum(1 for e in entries if id(e) in match and _toc_core(e)[0].rstrip(".") == nums[id(match[id(e)])])
    decimal = decimal >= 0.8 * max(1, len(match))
    # which headings had their children listed in the template TOC
    listed_parent = set()
    for a, b in zip(entries, entries[1:]):
        if id(a) in match and _toc_level(b) == _toc_level(a) + 1:
            listed_parent.add(id(match[id(a)]))
    removed = 0
    for e in entries:
        if id(e) not in match and not any("TOC" in (x.text or "") for x in e.iter(qn("w:instrText"))):
            e.getparent().remove(e)
            removed += 1
    proto = {}
    for e in entries:
        if e.getparent() is not None:
            proto.setdefault(_toc_level(e), e)
    entry_of = {id(h): e for e in entries if id(e) in match and e.getparent() is not None for h in [match[id(e)]]}
    last_entry, parent_stack = None, {}
    for h in heads:
        lv = _heading_level(h)
        parent_stack[lv] = h
        if id(h) in entry_of:
            e = entry_of[id(h)]
            if decimal:
                t0 = e.find(".//" + qn("w:t"))
                if t0 is not None and re.fullmatch(r"[\d.]+", (t0.text or "").strip()):
                    t0.text = nums[id(h)]
            last_entry = e
            continue
        parent = parent_stack.get(lv - 1)
        if lv < 2 or parent is None or id(parent) not in listed_parent or proto.get(lv) is None or last_entry is None:
            continue
        num = nums[id(h)] if decimal else ""
        ne = clone(proto[lv])
        for ch in list(ne):
            if ch.tag != qn("w:pPr"):
                ne.remove(ch)
        rpr = _run_props(proto[lv])
        for i, txt in enumerate([num, para_text(h).strip(), ""]):
            if i:
                r = make_run("", rpr)
                r.remove(r.find(qn("w:t")))
                etree.SubElement(r, qn("w:tab"))
                ne.append(r)
            if txt:
                ne.append(make_run(txt, rpr))
        last_entry.addnext(ne)
        last_entry = ne
    return removed


def request_field_update(doc):
    """Ask Word to refresh TOC/fields when the document is opened."""
    settings = doc.settings.element
    for x in settings.findall(qn("w:updateFields")):
        settings.remove(x)
    uf = etree.SubElement(settings, qn("w:updateFields"))
    uf.set(qn("w:val"), "true")
    for fc in body(doc).iter(qn("w:fldChar")):
        if fc.get(qn("w:fldCharType")) == "begin":
            fc.set(qn("w:dirty"), "true")
