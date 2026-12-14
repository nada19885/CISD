"""
Stage 1 - native document ingestion (no LLM).

Produces, per uploaded file:
    document record  {document_id, filename, role, sha256, parse_status, coverage, issues[]}
    content blocks   {block_id, document_id, kind, locator, context, text, cells?, flags?}
    assets           {asset_id, document_id, path, mime, anchor, status}

Rules honoured (ISRA/PT blueprints):
  * Excel: every sheet, merged context, formulas + cached values read separately
    (openpyxl never recalculates), hidden option-list columns and data-validation
    sources are NOT treated as answers, "Select"/"To be filled" is UNANSWERED,
    blank is different from an explicit "No".
  * PDF: page-indexed text blocks with bounding boxes; image-only pages get a
    `scanned_text_unavailable` placeholder that the OCR step (ocr.py) replaces with the text it reads.
  * Word: ordered paragraphs/tables with heading path anchors; images preserved.
  * Images (uploaded files and images embedded in PDF/Word/Excel) are stored as assets; their text is read
    later by the OCR step, in a background job (one model call per image is too slow for the upload request).
  * Macros are never executed; encrypted / unreadable files are flagged.
"""
import io
import os
import re

from .config import ALLOWED_EXTENSIONS, SETTINGS
from .util import is_placeholder, sha256

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp"}


class IngestError(Exception):
    pass


def _fmt(v):
    if v is None:
        return ""
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d")
    s = str(v).strip()
    return s


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------
def _coord_ranges(sqref):
    from openpyxl.utils.cell import range_boundaries
    for part in str(sqref).split():
        try:
            yield range_boundaries(part.replace("$", ""))
        except Exception:
            continue


def parse_xlsx(data, document_id):
    import openpyxl
    from openpyxl.utils import get_column_letter
    from openpyxl.utils.cell import range_boundaries

    try:
        wb_f = openpyxl.load_workbook(io.BytesIO(data), data_only=False, keep_vba=False)
        wb_v = openpyxl.load_workbook(io.BytesIO(data), data_only=True, keep_vba=False)
    except Exception as e:  # encrypted or corrupt workbook
        raise IngestError(f"Workbook could not be opened ({e.__class__.__name__}); it may be encrypted or corrupt.")

    blocks, assets, issues = [], [], []
    for ws in wb_f.worksheets:
        wv = wb_v[ws.title]
        if ws.sheet_state != "visible":
            issues.append(f"Sheet '{ws.title}' is hidden ({ws.sheet_state}); parsed but flagged.")
        hidden_cols = {k for k, d in ws.column_dimensions.items() if d.hidden}
        # columns hidden through ranges (min/max) are expanded
        for k, d in ws.column_dimensions.items():
            if d.hidden and d.min and d.max:
                for ci in range(d.min, d.max + 1):
                    hidden_cols.add(get_column_letter(ci))

        # data-validation sources (option lists) and targets
        dv_source_cells, dv_options = set(), {}
        for dv in ws.data_validations.dataValidation:
            if dv.type != "list" or not dv.formula1:
                continue
            f1 = str(dv.formula1)
            options = None
            if f1.startswith('"'):
                options = [o.strip() for o in f1.strip('"').split(",")]
            else:
                ref = f1.split("!")[-1].replace("$", "")
                try:
                    c1, r1, c2, r2 = range_boundaries(ref)
                    options = []
                    for r in range(r1, r2 + 1):
                        for c in range(c1, c2 + 1):
                            coord = f"{get_column_letter(c)}{r}"
                            dv_source_cells.add(coord)
                            val = wv[coord].value
                            if val is not None:
                                options.append(_fmt(val))
                except Exception:
                    pass
            for (c1, r1, c2, r2) in _coord_ranges(dv.sqref):
                for r in range(r1, r2 + 1):
                    for c in range(c1, c2 + 1):
                        dv_options[f"{get_column_letter(c)}{r}"] = [o for o in (options or []) if not is_placeholder(o)]

        # merged cells -> top-left map (vertical merges propagate label context)
        merged = {}
        for mr in ws.merged_cells.ranges:
            c1, r1, c2, r2 = mr.min_col, mr.min_row, mr.max_col, mr.max_row
            tl = f"{get_column_letter(c1)}{r1}"
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    coord = f"{get_column_letter(c)}{r}"
                    if coord != tl:
                        merged[coord] = (tl, r2 > r1)

        section, headers = None, {}
        for row in ws.iter_rows():
            cells, raw, flags = {}, {}, {}
            bold_count, non_empty = 0, 0
            r_idx = row[0].row if row else None
            for c in row:
                coord = c.coordinate
                col = re.sub(r"\d+", "", coord)
                if col in hidden_cols or coord in dv_source_cells:
                    continue
                fval = c.value
                vval = wv[coord].value
                if coord in merged:
                    tl, vertical = merged[coord]
                    if vertical and wv[tl].value is not None and col in ("A", "B"):
                        cells[coord] = _fmt(wv[tl].value)
                        flags[coord] = f"merged_from:{tl}"
                    continue
                is_formula = isinstance(fval, str) and fval.startswith("=")
                if fval is None and vval is None:
                    if coord in dv_options:  # answer cell left blank
                        cells[coord] = None
                        flags[coord] = "blank"
                    continue
                shown = vval if is_formula else fval
                if is_formula and vval is None:
                    flags[coord] = "formula_without_cached_value"
                    issues.append(f"{ws.title}!{coord}: formula has no cached value (workbook not recalculated); treated as unknown.")
                    cells[coord] = None
                    raw[coord] = fval
                    continue
                txt = _fmt(shown)
                if is_placeholder(txt):
                    cells[coord] = None
                    raw[coord] = txt
                    flags[coord] = "unanswered"
                else:
                    cells[coord] = txt
                    non_empty += 1
                    if c.font is not None and c.font.bold:
                        bold_count += 1
                if c.comment is not None:
                    flags[coord + ":comment"] = c.comment.text.strip()[:500]
            if not cells:
                continue
            filled = {k: v for k, v in cells.items() if v}
            # section header: one filled cell, no answers in row
            if len(filled) == 1 and not any(f == "unanswered" for f in flags.values()) and len(next(iter(filled.values()))) < 120:
                only = next(iter(filled.values()))
                if bold_count >= 1 or len(cells) == 1:
                    section = only
                    headers = {}
            # header row: >=2 short bold labels
            elif len(filled) >= 2 and bold_count >= len(filled) - 0 and all(len(v) < 60 for v in filled.values()):
                headers = {re.sub(r"\d+", "", k): v for k, v in filled.items()}
            cols = sorted({re.sub(r"\d+", "", k) for k in cells}, key=lambda x: (len(x), x))
            rng = f"{cols[0]}{r_idx}:{cols[-1]}{r_idx}" if len(cols) > 1 else f"{cols[0]}{r_idx}"
            parts = []
            for k in sorted(cells, key=lambda x: (len(re.sub(r'\d+', '', x)), x)):
                col = re.sub(r"\d+", "", k)
                label = headers.get(col, col)
                v = cells[k]
                if v is None:
                    why = flags.get(k, "blank")
                    rv = raw.get(k)
                    shown = f"<UNANSWERED{': ' + repr(rv) if rv else ''}>" if why in ("unanswered", "blank") else f"<UNKNOWN: {why}>"
                    if k in dv_options and dv_options[k]:
                        shown += f" (options: {', '.join(dv_options[k][:8])})"
                    parts.append(f"{label}={shown}")
                else:
                    parts.append(f"{label}={v}")
                if flags.get(k + ":comment"):
                    parts.append(f"[comment on {k}: {flags[k + ':comment']}]")
            text = f"Sheet '{ws.title}'" + (f" / section '{section}'" if section else "") + f" / row {r_idx}: " + " | ".join(parts)
            blocks.append({
                "kind": "xlsx_row", "document_id": document_id,
                "locator": {"sheet": ws.title, "range": rng, "row": r_idx},
                "context": {"section": section, "headers": headers},
                "cells": cells, "flags": flags, "text": text,
            })
        # embedded images
        for img in getattr(ws, "_images", []) or []:
            try:
                anchor = img.anchor._from
                cell = f"{get_column_letter(anchor.col + 1)}{anchor.row + 1}"
                assets.append({"data": img._data(), "ext": ".png", "anchor": {"sheet": ws.title, "cell": cell},
                               "status": "image_review_pending"})
            except Exception:
                issues.append(f"Sheet '{ws.title}': an embedded image could not be extracted.")
    return blocks, assets, issues


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------
def parse_csv(data, document_id):
    import csv
    text = data.decode("utf-8-sig", errors="replace")
    rows = list(csv.reader(io.StringIO(text)))
    blocks = []
    if not rows:
        return blocks, [], ["CSV is empty"]
    header = rows[0]
    for i, r in enumerate(rows[1:], start=2):
        if not any(x.strip() for x in r):
            continue
        parts = []
        for h, v in zip(header, r):
            parts.append(f"{h}={'<UNANSWERED>' if is_placeholder(v) else v}")
        blocks.append({"kind": "csv_row", "document_id": document_id, "locator": {"row": i},
                       "context": {"headers": header}, "text": f"row {i}: " + " | ".join(parts)})
    return blocks, [], []


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------
def pymupdf_module():
    """PyMuPDF, or None. Imported as `pymupdf` first (some envs have an unrelated `fitz` package that shadows the
    old name)."""
    for _name in ("pymupdf", "fitz"):
        try:
            _m = __import__(_name)
            if callable(getattr(_m, "open", None)) and hasattr(_m, "Rect"):
                return _m
        except Exception:  # noqa: BLE001
            continue
    return None


def parse_pdf(data, document_id):
    blocks, assets, issues = [], [], []
    fitz = pymupdf_module()
    if fitz is None:
        try:
            import pdfplumber
        except ImportError:
            raise IngestError("No PDF parser installed (add 'pymupdf' or 'pdfplumber' to the code env).")
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for pno, page in enumerate(pdf.pages, start=1):
                t = page.extract_text() or ""
                if len(t.strip()) < 30:
                    issues.append(f"Page {pno}: scanned_text_unavailable - read by the OCR step (needs PyMuPDF).")
                    blocks.append({"kind": "pdf_page_unreadable", "document_id": document_id,
                                   "locator": {"page": pno}, "text": f"[page {pno}: scanned_text_unavailable]",
                                   "flags": {"status": "scanned_text_unavailable"}})
                    continue
                for j, para in enumerate([p for p in re.split(r"\n\s*\n", t) if p.strip()]):
                    blocks.append({"kind": "pdf_text", "document_id": document_id,
                                   "locator": {"page": pno, "block": j}, "text": f"[p.{pno}] {para.strip()}"})
        return blocks, assets, issues

    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as e:
        raise IngestError(f"PDF could not be opened ({e.__class__.__name__}).")
    if doc.needs_pass:
        raise IngestError("PDF is password protected.")
    for pno in range(doc.page_count):
        page = doc[pno]
        label = page.get_label() if hasattr(page, "get_label") else ""
        raw_blocks = page.get_text("blocks")
        text_len = sum(len(b[4].strip()) for b in raw_blocks if b[6] == 0)
        images = page.get_images(full=True)
        if text_len < 30:
            status = "scanned_text_unavailable" if images else "empty_page"
            issues.append(f"Page {pno + 1}: {status}" + (" - read by the OCR step." if images else "."))
            blocks.append({"kind": "pdf_page_unreadable", "document_id": document_id,
                           "locator": {"page": pno + 1, "printed_page": label or None},
                           "text": f"[page {pno + 1}: {status} - content not read automatically]",
                           "flags": {"status": status}})
        # tables (heuristic; flagged as such)
        table_boxes = []
        try:
            for ti, tab in enumerate(page.find_tables().tables):
                rows = tab.extract()
                if not rows or len(rows) < 2:
                    continue
                table_boxes.append(fitz.Rect(tab.bbox))
                header = [_fmt(h) for h in rows[0]]
                for ri, r in enumerate(rows[1:], start=1):
                    parts = [f"{h or 'col' + str(ci + 1)}={_fmt(v) or '<blank>'}" for ci, (h, v) in enumerate(zip(header, r))]
                    blocks.append({"kind": "pdf_table_row", "document_id": document_id,
                                   "locator": {"page": pno + 1, "table": ti, "row": ri, "printed_page": label or None},
                                   "flags": {"extraction": "heuristic_table"},
                                   "text": f"[p.{pno + 1} table {ti + 1} row {ri}] " + " | ".join(parts)})
        except Exception:
            pass
        for b in raw_blocks:
            x0, y0, x1, y1, txt, bno, btype = b[:7]
            if btype != 0 or not txt.strip():
                continue
            r = fitz.Rect(x0, y0, x1, y1)
            if any(tb.intersects(r) and (tb & r).get_area() > 0.6 * r.get_area() for tb in table_boxes):
                continue
            blocks.append({"kind": "pdf_text", "document_id": document_id,
                           "locator": {"page": pno + 1, "block": bno, "bbox": [round(x0), round(y0), round(x1), round(y1)],
                                       "printed_page": label or None},
                           "text": f"[p.{pno + 1}] " + re.sub(r"[ \t]+", " ", txt.strip())})
        for img in images:
            xref = img[0]
            try:
                info = doc.extract_image(xref)
                if info and info.get("width", 0) >= 60 and info.get("height", 0) >= 60:
                    assets.append({"data": info["image"], "ext": "." + info.get("ext", "png"),
                                   "anchor": {"page": pno + 1}, "status": "image_review_pending"})
            except Exception:
                issues.append(f"Page {pno + 1}: image xref {xref} could not be extracted.")
    return blocks, assets, issues


# ---------------------------------------------------------------------------
# Word
# ---------------------------------------------------------------------------
def parse_docx(data, document_id):
    from docx import Document
    from docx.oxml.ns import qn

    try:
        d = Document(io.BytesIO(data))
    except Exception as e:
        raise IngestError(f"Word document could not be opened ({e.__class__.__name__}).")
    blocks, assets, issues = [], [], []
    heading_path = []
    p_idx, t_idx = 0, 0
    rels = d.part.rels
    for el in d.element.body.iterchildren():
        tag = el.tag.split("}")[1]
        if tag == "p":
            p_idx += 1
            style = ""
            ps = el.find(qn("w:pPr"))
            if ps is not None and ps.find(qn("w:pStyle")) is not None:
                style = ps.find(qn("w:pStyle")).get(qn("w:val")) or ""
            sname = d.styles.get_by_id(style, 1).name if style else "Normal"
            text = "".join(el.xpath(".//w:t/text()")).strip()
            m = re.match(r"(?i)heading\s*(\d)", sname or "")
            if m and text:
                lvl = int(m.group(1))
                heading_path = heading_path[:lvl - 1] + [text]
            for blip in el.xpath(".//a:blip"):
                rid = blip.get(qn("r:embed"))
                if rid and rid in rels and "image" in rels[rid].reltype:
                    part = rels[rid].target_part
                    ext = os.path.splitext(part.partname)[1] or ".png"
                    assets.append({"data": part.blob, "ext": ext,
                                   "anchor": {"heading_path": list(heading_path), "paragraph": p_idx},
                                   "status": "image_review_pending"})
            if text:
                hp = " > ".join(heading_path)
                blocks.append({"kind": "docx_paragraph", "document_id": document_id,
                               "locator": {"heading_path": list(heading_path), "paragraph": p_idx},
                               "context": {"style": sname},
                               "text": (f"[{hp}] " if hp else "") + text})
        elif tag == "tbl":
            t_idx += 1
            rows = el.findall(qn("w:tr"))
            header = None
            for ri, tr in enumerate(rows):
                vals = []
                for tc in tr.iter(qn("w:tc")):
                    vals.append(" ".join(t for t in ("".join(p.xpath(".//w:t/text()")) for p in tc.findall(qn("w:p"))) if t).strip())
                dedup = []
                for v in vals:
                    if not dedup or dedup[-1] != v:
                        dedup.append(v)
                if ri == 0:
                    header = dedup
                    continue
                if not any(dedup):
                    continue
                if header and len(header) == len(dedup):
                    parts = [f"{h}={v if v else '<blank>'}" for h, v in zip(header, dedup)]
                else:
                    parts = [v if v else "<blank>" for v in dedup]
                hp = " > ".join(heading_path)
                blocks.append({"kind": "docx_table_row", "document_id": document_id,
                               "locator": {"heading_path": list(heading_path), "table": t_idx, "row": ri + 1},
                               "context": {"headers": header},
                               "text": (f"[{hp}] " if hp else "") + f"table {t_idx} row {ri + 1}: " + " | ".join(parts)})
    return blocks, assets, issues


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------
def parse_document(filename, data, document_id):
    ext = os.path.splitext(filename.lower())[1]
    if ext not in ALLOWED_EXTENSIONS:
        raise IngestError(f"File type {ext} is not allowed. Convert legacy formats (.xls/.doc) first.")
    if len(data) > SETTINGS["max_upload_mb"] * 1024 * 1024:
        raise IngestError("File exceeds the configured size limit.")
    if ext in (".xlsx", ".xlsm"):
        return parse_xlsx(data, document_id)
    if ext == ".csv":
        return parse_csv(data, document_id)
    if ext == ".pdf":
        return parse_pdf(data, document_id)
    if ext == ".docx":
        return parse_docx(data, document_id)
    if ext in IMAGE_EXT:
        return [], [{"data": data, "ext": ext, "anchor": {"file": filename}, "status": "image_review_pending"}], []
    raise IngestError("Unsupported file type")


def chunk_blocks(blocks, max_chars=None):
    """Groups blocks (already ordered) into chunks bounded by size and document."""
    max_chars = max_chars or SETTINGS["extraction_chunk_chars"]
    chunks, cur, size, cur_doc = [], [], 0, None
    for b in blocks:
        t = len(b["text"]) + 12
        if cur and (size + t > max_chars or b["document_id"] != cur_doc):
            chunks.append(cur)
            cur, size = [], 0
        cur.append(b)
        size += t
        cur_doc = b["document_id"]
    if cur:
        chunks.append(cur)
    return chunks
