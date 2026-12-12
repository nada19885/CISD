"""Synthetic ISRA run: rules -> findings integration -> draft export. Usage: python3 tests/run_isra_export.py OUT.docx"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "dataiku", "project_lib", "python"), HERE]

from cisd.isra.export import build_report, export_gates  # noqa: E402
from cisd.isra.risk import _finding_from, integrate_findings  # noqa: E402
from cisd.pipelines import recompute_isra  # noqa: E402
from synthetic import isra_state  # noqa: E402

for _t in ("TEMPLATE_ISRA.docx", "TEMPLATE_PT.docx"):
    if not os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "local_dev", _t)):
        sys.exit(f"local_dev/{_t} is missing: the approved bank templates are not stored in the repository - copy them "
                 "into local_dev/ to run this test.")


st = isra_state()
recompute_isra(st)
v = st["valuation"]
print("valuation:", v["asset_value"], v["numeric_class"], v["criticality"], v["criticality_status"])
for k, r in st["controls"].items():
    print(f"  {k:5} {r['applicability']:16} {r['validation']:15} {r.get('route') or ''}")
llm = _finding_from({"title": "MFA is not implemented for customer facing access", "related_questions": ["AC02"],
                     "risk_area": "Access Control", "description": "Customer login relies on a password only.",
                     "impact_statement": "Account takeover of customer accounts.", "impact": 5, "likelihood": 4,
                     "recommendation": "Implement MFA (OTP) for customer login.", "fact_ids": ["F001"]},
                    {"F001"}, "llm3")
integrate_findings(st, [llm])
recompute_isra(st)
for f in st["findings"]:
    print(f"  {f['finding_id']} {f['severity'] or '-':9} {f['title']}")
print("uncovered:", st["uncovered_controls"])
for g in export_gates(st):
    print("  gate", g["level"], g["message"][:110])
data, issues = build_report(st, "draft", template_path=os.path.join(HERE, "..", "local_dev", "TEMPLATE_ISRA.docx"))
out = sys.argv[1] if len(sys.argv) > 1 else "isra_out.docx"
open(out, "wb").write(data)
print("wrote", out, len(data), "issues:", issues)
