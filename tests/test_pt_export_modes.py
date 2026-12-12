"""PT export edge cases: reviewed (all approved), zero findings completed, zero findings not completed."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "dataiku", "project_lib", "python"), HERE]

from cisd import docx_engine as E  # noqa: E402
from cisd.pt.export import build_report, export_gates  # noqa: E402
from synthetic import pt_state  # noqa: E402

for _t in ("TEMPLATE_ISRA.docx", "TEMPLATE_PT.docx"):
    if not os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "local_dev", _t)):
        sys.exit(f"local_dev/{_t} is missing: the approved bank templates are not stored in the repository - copy them "
                 "into local_dev/ to run this test.")


TPL = os.path.join(HERE, "..", "local_dev", "TEMPLATE_PT.docx")


def text_of(data):
    doc = E.load(data)
    return "\n".join(E.para_text(p) for p in doc.element.body.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"))


def blocking(st):
    return [g["message"] for g in export_gates(st) if g["level"] == "block"]


# 1. reviewed: resolve everything
st = pt_state()
for f in st["pt"]["findings"]:
    for k, v in (("severity", "Medium"), ("impact", "Moderate"), ("likelihood", "Likely")):
        if not f["ratings"][k]["value"]:
            f["ratings"][k] = {"value": v, "source": "analyst", "status": "provided"}
    f["fields"]["owasp"] = {"value": "A07", "status": "confirmed", "origin": "analyst"}
    f["new_existing"] = {"value": "New", "source": "tester", "ref": None}
    f["review_status"] = "approved"
st["pt"]["tools"][1]["status"] = "confirmed"
st["metadata"]["doc_reference"] = "BSF/ISMS/PT/2026/101"
assert blocking(st) == [], blocking(st)
data, issues = build_report(st, "reviewed", template_path=TPL)
assert not issues, issues
t = text_of(data)
assert "Pending review" not in t and "(proposed)" not in t and "DRAFT" not in t
assert "three vulnerabilities were identified: one High and two Medium" in t, t[t.find("During the pen"):][:200]
print("reviewed ok", len(data))

# 2. zero findings, test completed -> explicit zero statement, no gate on findings
st = pt_state()
st["pt"]["findings"] = []
data, issues = build_report(st, "draft", template_path=TPL)
t = text_of(data)
assert "no vulnerabilities were identified" in t and "No vulnerabilities were identified during the penetration" in t
assert not any("not zero findings" in m for m in blocking(st))
print("zero-completed ok")

# 3. zero findings, test NOT completed -> pending, never 'zero findings'; reviewed blocked
st["metadata"]["test_completed"] = None
data, issues = build_report(st, "draft", template_path=TPL)
t = text_of(data)
assert "Testing results are pending" in t and "no vulnerabilities were identified" not in t.lower()
assert any("not zero findings" in m for m in blocking(st))
print("zero-pending ok")

# 4. unapproved findings are excluded from a reviewed export (gate also blocks)
st = pt_state()
st["pt"]["findings"][0]["review_status"] = "approved"
data, _ = build_report(st, "reviewed", template_path=TPL)
t = text_of(data)
assert "Concurrent session" not in t and "Weak password policy" in t
print("reviewed-filter ok")
