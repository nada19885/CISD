"""Synthetic PT run: summary -> gates -> draft export (with one linked screenshot). Usage: run_pt_export.py OUT.docx"""
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "dataiku", "project_lib", "python"), HERE]

from PIL import Image, ImageDraw  # noqa: E402

from cisd.pt.export import build_report, export_gates  # noqa: E402
from cisd.pt.pipeline import summary  # noqa: E402
from cisd.storage import get_store  # noqa: E402
from synthetic import pt_state  # noqa: E402

for _t in ("TEMPLATE_ISRA.docx", "TEMPLATE_PT.docx"):
    if not os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "local_dev", _t)):
        sys.exit(f"local_dev/{_t} is missing: the approved bank templates are not stored in the repository - copy them "
                 "into local_dev/ to run this test.")


st = pt_state()
img = Image.new("RGB", (900, 420), "white")
ImageDraw.Draw(img).text((30, 30), "Synthetic screenshot: session still active after 25 minutes", fill="black")
buf = io.BytesIO()
img.save(buf, "PNG")
get_store().write_bytes("assessments/APT/assets/IMG001.png", buf.getvalue())
st["assets"].append({"asset_id": "IMG001", "path": "assessments/APT/assets/IMG001.png", "ext": ".png",
                     "purpose": "finding_evidence", "finding_id": "PT002",
                     "caption": "Session remained active after 25 minutes of inactivity."})
st["pt"]["summary"] = summary(st)
print(st["pt"]["summary"]["paragraph"])
for g in export_gates(st):
    print("  gate", g["level"], g["message"][:120])
mode = sys.argv[2] if len(sys.argv) > 2 else "draft"
data, issues = build_report(st, mode, template_path=os.path.join(HERE, "..", "local_dev", "TEMPLATE_PT.docx"))
out = sys.argv[1] if len(sys.argv) > 1 else "pt_out.docx"
open(out, "wb").write(data)
print("wrote", out, len(data), "issues:", issues)
