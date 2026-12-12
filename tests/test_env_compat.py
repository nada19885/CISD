"""
Checks the library resolution and every parser in the current interpreter.
Run it with the Dataiku code env's python to validate an environment:

    python tests/test_env_compat.py
"""
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "dataiku", "project_lib", "python"))

from cisd import compat, ingest, tools  # noqa: E402

rep = compat.environment_report()
print(rep)
bad = [k for k, v in rep.items() if k != "python" and not v["usable"]]
assert not bad, f"unusable libraries: {bad}"

pdfmod = compat.pymupdf()
assert pdfmod is not None and pdfmod.__name__ == "pymupdf" or getattr(pdfmod, "Document", None), "PyMuPDF not resolved"

# PDF (native text) through PyMuPDF and through the pdfplumber fallback
doc = pdfmod.open()
page = doc.new_page()
page.insert_text((72, 72), "APP_NAME: Digital Payment Portal - hypothetical sample text for parsing.", fontsize=10)
page.insert_text((72, 100), "AC02: MFA is not enforced for customers; password only.", fontsize=10)
pdf = doc.tobytes()
blocks, _, issues = ingest.parse_pdf(pdf, "D001")
assert any("Digital Payment Portal" in b["text"] for b in blocks), (blocks, issues)
assert "Digital Payment Portal" in tools.parse_doc_to_text("x.pdf", pdf)

# DOCX
from docx import Document  # noqa: E402
d = Document()
d.add_paragraph("APP_NAME: Digital Payment Portal")
t = d.add_table(rows=2, cols=2)
t.cell(0, 0).text, t.cell(0, 1).text, t.cell(1, 0).text, t.cell(1, 1).text = "Question", "Answer", "MFA?", "No"
b = io.BytesIO()
d.save(b)
blocks, _, _ = ingest.parse_docx(b.getvalue(), "D002")
assert any("Digital Payment Portal" in x["text"] for x in blocks) and any("MFA?" in x["text"] for x in blocks)

# XLSX / CSV
import openpyxl  # noqa: E402
wb = openpyxl.Workbook()
ws = wb.active
ws.append(["Question", "Answer"])
ws.append(["Is MFA enforced?", "No"])
b = io.BytesIO()
wb.save(b)
blocks, _, _ = ingest.parse_xlsx(b.getvalue(), "D003")
assert any("MFA" in x["text"] for x in blocks)
assert "MFA" in tools.parse_spreadsheet_to_text("q.xlsx", b.getvalue())
assert "MFA" in tools.parse_spreadsheet_to_text("q.csv", b"Question,Answer\nIs MFA enforced?,No\n")
print("env compat ok - python", sys.version.split()[0], "pymupdf via", pdfmod.__name__)
