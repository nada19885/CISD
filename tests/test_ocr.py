"""
OCR step test (no Dataiku, no templates needed): a stub vision model + the mock text LLM, through the Flask routes.

    python tests/test_ocr.py

Covers: uploaded image files, scanned PDF pages, images embedded in PDF and Word files, duplicates, skipped page
images, roles (OCR text from a scope document never becomes a PT candidate), the OCR flag on facts and candidates,
failures that do not stop the job, the circuit breaker and per-run cap, re-runs that only read what is new,
unique block ids after a document is removed, the CR/BRD tool fallback for scanned PDFs, and the diagnostics test.
"""
import io
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "local_dev"))
STORE = tempfile.mkdtemp(prefix="cisd_ocr_store_")

from PIL import Image, ImageDraw  # noqa: E402
from PIL.PngImagePlugin import PngInfo  # noqa: E402

from run_local import create_app  # noqa: E402

app = create_app(STORE, user="analyst1")
C = app.test_client()
from cisd import llm, ocr, tools  # noqa: E402
from cisd.config import SETTINGS  # noqa: E402
from mock_llm import mock_vision  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


# ---------------------------------------------------------------------------
# test images and the stub vision model
# ---------------------------------------------------------------------------
def png(w, h, text=None, fill=(235, 235, 235)):
    im = Image.new("RGB", (w, h), fill)
    ImageDraw.Draw(im).rectangle([5, 5, w - 6, h - 6], outline=(0, 0, 0))
    info = None
    if text:
        info = PngInfo()
        info.add_text("cisd_ocr", text)
    buf = io.BytesIO()
    im.save(buf, format="PNG", pnginfo=info)
    return buf.getvalue()


RED, BLUE = (200, 30, 30), (30, 30, 200)
BY_SIZE = {(400, 220): "ALERT: Missing HSTS header\n\nResponse headers | Strict-Transport-Security | absent"}
BY_COLOUR = {RED: "FINDING: Session not invalidated after logout | severity: Medium",
             BLUE: "FINDING: SQL injection in login form | severity: Critical"}
STUB = {"calls": [], "fail_sizes": set(), "always_fail": False}


def stub_vision(system, text, image, mime):
    im = Image.open(io.BytesIO(image))
    STUB["calls"].append(im.size)
    if STUB["always_fail"]:
        raise RuntimeError("connection refused (test)")
    if im.size in STUB["fail_sizes"]:
        raise RuntimeError("model timeout (test)")
    if im.info.get("cisd_ocr"):
        return im.info["cisd_ocr"]
    if im.size in BY_SIZE:
        return BY_SIZE[im.size]
    px = im.convert("RGB").getpixel((im.size[0] // 2, im.size[1] // 2))
    return BY_COLOUR.get(px, "NO_TEXT")


llm.set_vision_backend(stub_vision)


def pdf(pages):
    """pages: list of dicts {text, images: [(rect, png)], scan: colour}."""
    import pymupdf
    d = pymupdf.open()
    for p in pages:
        pg = d.new_page()
        if p.get("text"):
            pg.insert_text((72, 72), p["text"], fontsize=10)
        for rect, data in p.get("images", []):
            pg.insert_image(pymupdf.Rect(*rect), stream=data)
        if p.get("scan"):
            pg.insert_image(pg.rect, stream=png(900, 1270, fill=p["scan"]))
    return d.tobytes()


def docx_with_image(paragraph, image):
    from docx import Document
    d = Document()
    d.add_paragraph(paragraph)
    d.add_picture(io.BytesIO(image))
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------
def api(method, path, json=None, data=None, expect=200):
    r = C.open(path, method=method, json=json, data=data,
               content_type=None if json is not None or data is None else "multipart/form-data")
    if r.status_code != expect:
        raise AssertionError(f"{method} {path} -> {r.status_code} {r.get_data(as_text=True)[:400]}")
    return r.get_json() if r.is_json else r.data


def upload(aid, items):
    data = {"files": [(io.BytesIO(b), name) for name, b, _ in items], "roles": [r for _, _, r in items]}
    return api("POST", f"/api/assessments/{aid}/documents", data=data)


def run_job(aid, stage):
    j = api("POST", f"/api/assessments/{aid}/jobs", json={"stage": stage, "params": {}})
    for _ in range(600):
        j = api("GET", f"/api/jobs/{j['job_id']}")
        if j["status"] != "running":
            break
        time.sleep(0.05)
    if j["status"] != "done":
        raise AssertionError(f"job {stage} {j['status']}: {j.get('error')}\n{j.get('trace')}")
    return api("GET", f"/api/assessments/{aid}")["state"]


def blocks_of(aid, doc_id):
    return api("GET", f"/api/assessments/{aid}/documents/{doc_id}/blocks")


# ---------------------------------------------------------------------------
print("== unit: image preparation and block splitting")
bmp = io.BytesIO()
Image.new("RGB", (300, 200), (255, 255, 255)).save(bmp, format="BMP")
data, mime = ocr.prepare_image(bmp.getvalue(), ".bmp")
check(mime == "image/png" and Image.open(io.BytesIO(data)).format == "PNG", "BMP is converted to PNG before sending")
big = io.BytesIO()
Image.new("RGB", (4000, 1000), (255, 255, 255)).save(big, format="PNG")
data, _ = ocr.prepare_image(big.getvalue(), ".png")
check(max(Image.open(io.BytesIO(data)).size) == SETTINGS["ocr_max_side_px"], "large images are scaled down to ocr_max_side_px")
small = png(300, 200)
check(ocr.prepare_image(small, ".png")[0] == small, "a normal PNG is sent unchanged")
for bad, why in ((png(40, 300), "tiny"), (b"not an image", "garbage")):
    try:
        ocr.prepare_image(bad, ".png")
        check(False, f"{why} image rejected")
    except ocr.Unsupported:
        check(True, f"{why} image is skipped, not sent")
bl = ocr.to_blocks("Application: Treasury\nHosting: On-premise\n\nThe system is used by the dealing room\nfor FX trades.\n\n"
                   "Host | Port | Service\n10.0.0.5 | 443 | https", "D001", {"asset_id": "IMG001"}, "image IMG001")
texts = [b["text"] for b in bl]
check(texts[:2] == ["[image IMG001 OCR] Application: Treasury", "[image IMG001 OCR] Hosting: On-premise"],
      "'Label: value' lines become separate passages")
check("[image IMG001 OCR] The system is used by the dealing room for FX trades." in texts, "prose lines are joined into one passage")
check(sum(1 for t in texts if "|" in t) == 2, "each table row is its own passage")
check(all(b["kind"] == "ocr_text" and b["flags"]["source"] == "ocr" for b in bl), "OCR passages are marked as OCR")

# ---------------------------------------------------------------------------
print("== PT: screenshots, scanned pages and embedded images")
aid = api("POST", "/api/assessments", json={"type": "pt", "name": "OCR PT"})["state"]["assessment_id"]
logo = png(120, 120)
report = pdf([{"text": "FINDING: Verbose error messages | severity: Low", "images": [((72, 100, 472, 320), png(400, 220)), ((480, 20, 560, 100), logo)]},
              {"text": "Second page of the tester report with enough native text.", "images": [((480, 20, 560, 100), logo)]},
              {"scan": RED}])
scope_scan = pdf([{"scan": BLUE}])
shot = png(500, 300, text="FINDING: Weak password policy | severity: High | observation: 6-character passwords accepted")
r = upload(aid, [("tester_report.pdf", report, "testing_results"), ("scope_scan.pdf", scope_scan, "scope"),
                 ("results_screenshot.png", shot, "testing_results")])
st = r["state"]
docs = {d["filename"]: d for d in st["documents"]}
check(docs["tester_report.pdf"]["parse_status"] == "partially_readable", "PDF with a scanned page is partially readable before OCR")
check(docs["results_screenshot.png"]["parse_status"] == "image_review_pending", "uploaded image waits for OCR")
st = run_job(aid, "prepare")
m = st["stages"]["ocr"]["meta"]
print("     ocr summary:", {k: m[k] for k in ("pages_read", "images_read", "no_text", "failed", "skipped", "duplicates", "pending", "new_blocks")})
check(m["pages_read"] == 2, f"both scanned pages read ({m['pages_read']})")
check(m["images_read"] == 2, f"screenshot file + embedded screenshot read ({m['images_read']})")
check(m["duplicates"] == 1, "the repeated logo is read once (duplicate)")
check(m["skipped"] == 2, "the images that make up the scanned pages are not read twice")
check(m["failed"] == 0 and m["pending"] == 0 and not st["stale"].get("ocr"), "nothing failed or left pending")
docs = {d["filename"]: d for d in st["documents"]}
check(all(d["parse_status"] == "readable" for d in docs.values()), "all three documents are readable after OCR")
check(docs["tester_report.pdf"]["ocr"] == {"pages_read": 1, "images_read": 1, "failed": 0}, "per-document OCR counts")
check(not any("scanned_text_unavailable" in i for i in docs["tester_report.pdf"]["issues"]), "the scanned-page issue is cleared")
rb = blocks_of(aid, docs["tester_report.pdf"]["document_id"])
check(not any(b["kind"] == "pdf_page_unreadable" for b in rb), "page placeholders are replaced by the text read")
ob = [b for b in rb if b["kind"] == "ocr_text"]
check(ob and all(b["role"] == "testing_results" for b in ob), "OCR passages keep the document's role")
order = [b["locator"].get("page") for b in rb]
check(order == sorted(order), f"OCR passages are in page order {order}")
ids = [b["block_id"] for b in rb]
check(len(ids) == len(set(ids)), "block ids are unique")
cands = {c["name"]: c for c in st["pt"]["candidates"]}
print("     candidates:", {k: (c["kind"], c.get("from_ocr")) for k, c in cands.items()})
check("Weak password policy" in cands and cands["Weak password policy"]["from_ocr"], "finding read from the screenshot is a candidate flagged OCR")
check("Session not invalidated after logout" in cands and cands["Session not invalidated after logout"]["from_ocr"], "finding read from a scanned report page is a candidate flagged OCR")
check("Verbose error messages" in cands and not cands["Verbose error messages"]["from_ocr"], "finding from native PDF text is not flagged OCR")
check("Missing HSTS header" in cands and cands["Missing HSTS header"]["kind"] == "raw_alert", "alert read from an embedded screenshot stays an unverified raw alert")
check(not any("sql" in n.lower() for n in cands), "text read from a SCOPE scan never becomes a candidate")
check(st["pt"].get("findings", []) == [], "nothing becomes a finding without tester confirmation")
assets = {a["asset_id"]: a for a in st["assets"]}
check({(a.get("ocr") or {}).get("status") for a in assets.values()} == {"done", "no_text", "duplicate", "skipped"},
      "every image has an OCR status (read, no text, duplicate, part of a scanned page)")
logos = [a for a in assets.values() if a["sha256"] == next(x for x in assets.values() if x["ocr"]["status"] == "duplicate")["sha256"]]
check(sorted(a["ocr"]["status"] for a in logos) == ["duplicate", "no_text"], "the logo: first copy has no text, second is a duplicate")
fact = next(f for f in st["facts"] if f.get("finding_ref") == "Weak password policy")
ev = api("POST", f"/api/assessments/{aid}/evidence", json={"fact_ids": [fact["fact_id"]]})
check(ev["blocks"] and ev["blocks"][0]["kind"] == "ocr_text" and ev["blocks"][0]["locator"].get("asset_id"),
      "evidence panel gets the OCR passage and the image it came from")
n_calls = len(STUB["calls"])
st = run_job(aid, "ocr")
check(len(STUB["calls"]) == n_calls and st["stages"]["ocr"]["meta"]["new_blocks"] == 0, "re-running OCR reads nothing twice")

# ---------------------------------------------------------------------------
print("== failures do not stop the job, and are retried")
aid2 = api("POST", "/api/assessments", json={"type": "pt", "name": "OCR failures"})["state"]["assessment_id"]
imgs = [(f"shot{i}.png", png(300 + i * 10, 200, text=f"OBSERVATION {i}: login page shows version"), "screenshot") for i in range(5)]
upload(aid2, imgs)
STUB["fail_sizes"] = {(310, 200)}
st = run_job(aid2, "ocr")
m = st["stages"]["ocr"]["meta"]
check(m["failed"] == 1 and m["images_read"] == 4, f"one failure, four read ({m['failed']}/{m['images_read']})")
check(st["stale"].get("ocr") and "could not be read" in st["stale"]["ocr"], "a visible warning says images could not be read")
check(m["errors"] and "timeout" in m["errors"][0], "the short error reason is recorded")
STUB["fail_sizes"] = set()
before = len(STUB["calls"])
st = run_job(aid2, "ocr")
check(len(STUB["calls"]) - before == 1 and st["stages"]["ocr"]["meta"]["images_read"] == 1, "the re-run retries only the failed image")
check(not st["stale"].get("ocr"), "the warning clears once everything is read")

aid3 = api("POST", "/api/assessments", json={"type": "pt", "name": "OCR model down"})["state"]["assessment_id"]
upload(aid3, imgs)
STUB["always_fail"] = True
before = len(STUB["calls"])
st = run_job(aid3, "ocr")
m = st["stages"]["ocr"]["meta"]
calls = len(STUB["calls"]) - before
check(m["failed"] == 3 and m["pending"] == 2, f"model unreachable: stops after 3 failures, 2 left pending ({m['failed']}/{m['pending']})")
check(calls == 3 * (SETTINGS["llm_max_retries"] + 1), f"bounded calls while the model is down ({calls})")
STUB["always_fail"] = False
SETTINGS["ocr_max_items_per_run"] = 2
st = run_job(aid3, "ocr")
check(st["stages"]["ocr"]["meta"]["images_read"] == 2 and st["stages"]["ocr"]["meta"]["pending"] == 3, "per-run cap leaves the rest pending")
SETTINGS["ocr_max_items_per_run"] = 200
st = run_job(aid3, "ocr")
check(sum(1 for a in st["assets"] if a["ocr"]["status"] == "done") == 5 and not st["stale"].get("ocr"), "the next run finishes the rest")

# ---------------------------------------------------------------------------
print("== block ids stay unique after a document is removed")
d0 = st["documents"][0]["document_id"]
api("POST", f"/api/assessments/{aid3}/documents/{d0}/remove", json={})
upload(aid3, [("later.png", png(640, 200, text="OBSERVATION: later upload"), "screenshot")])
st = run_job(aid3, "ocr")
allb = []
for d in st["documents"]:
    if not d.get("removed"):
        allb += [b["block_id"] for b in blocks_of(aid3, d["document_id"])]
check(len(allb) == len(set(allb)), f"no duplicate block ids ({len(allb)} blocks)")

# ---------------------------------------------------------------------------
print("== ISRA: image inside a Word questionnaire and an uploaded diagram")
aid4 = api("POST", "/api/assessments", json={"type": "isra", "name": "OCR ISRA"})["state"]["assessment_id"]
q = docx_with_image("APPLICATION NAME: Treasury Dealing", png(420, 160, text="HOSTING: On-premise data centre\nMFA: Yes"))
diagram = png(800, 500, text="Internet | WAF | DMZ web server\nINTERNET FACING: Yes")
upload(aid4, [("technical_questionnaire.docx", q, "technical_questionnaire"), ("network.png", diagram, "network_diagram")])
st = run_job(aid4, "ocr")
st = run_job(aid4, "extract")
attrs = {f["attribute"]: f for f in st["facts"]}
check("HOSTING" in attrs and attrs["HOSTING"]["from_ocr"], "fact read from the image inside the Word file is flagged OCR")
check("INTERNET_FACING" in attrs and attrs["INTERNET_FACING"]["from_ocr"], "fact read from the uploaded diagram is flagged OCR")
check("APPLICATION_NAME" in attrs and not attrs["APPLICATION_NAME"]["from_ocr"], "fact from native Word text is not flagged")
qb = blocks_of(aid4, st["documents"][0]["document_id"])
check([b["kind"] for b in qb][:2] == ["docx_paragraph", "ocr_text"], "the Word image text follows its paragraph")

# ---------------------------------------------------------------------------
print("== CR / BRD tools: scanned PDF pages")
text = tools.parse_doc_to_text("cr.pdf", pdf([{"text": "Change request CR-1042: add an FX API for the dealing room."}, {"scan": RED}]))
check("CR-1042" in text and "Session not invalidated" in text, "native text kept and the scanned page read by OCR")
STUB["always_fail"] = True
try:
    tools.parse_doc_to_text("scan.pdf", pdf([{"scan": RED}]))
    check(False, "fully scanned PDF with the model down gives a clear error")
except tools.ToolError as e:
    check("OCR could not read" in str(e), "fully scanned PDF with the model down gives a clear error")
STUB["always_fail"] = False

# ---------------------------------------------------------------------------
print("== diagnostics")
llm.set_vision_backend(mock_vision)
dg = api("GET", "/api/llm/test")
mm = next(x for x in dg["models"] if x["kind"] == "multimodal")
check(mm["ok"] and "OCR test passed" in mm["detail"], "the vision model is tested with a generated image")
check(api("GET", "/api/modules").get("ocr", "missing") is None, "module self-check includes ocr")

print("\nALL PASSED" if not FAILS else f"\n{len(FAILS)} FAILED")
sys.exit(1 if FAILS else 0)
