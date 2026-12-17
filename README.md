# CISD Assessment Workbench (Dataiku)

This is a Dataiku Standard Webapp (HTML/CSS/JS and a Python/Flask backend) that replaces the Streamlit
"BSF Cybersecurity Portal". It produces three things:

* **ISRA** – an Information Security Risk Assessment report, built from several questionnaires and other evidence.
* **Grey Box PT** – a penetration testing report. Findings come **only** from the tester.
* **CR Summarizer** and **BRD Gap Detector** – the same prompts and logic as the previous portal.

## How the CISD comments are addressed

| # | Comment | Implementation |
|---|---------|----------------|
| 1 | Report formatting differs from the approved format | The management-approved Word templates (`TEMPLATE_ISRA.docx`, `TEMPLATE_PT.docx`) are filled **in place**: tables, content controls (dropdowns, dates, checkboxes), headers, the severity chart, the table of contents, and the approved severity colours. Sample content in the templates is removed, and the export reports any sample text that remains. |
| 2 | PT report invents findings from questionnaires | Only facts from documents with the role *testing results* or *tester notes*, or a manual tester entry, can become a finding **candidate**. A candidate becomes a finding only when the tester confirms it (a note is optional). Tester ratings are kept as given; a missing rating is only *proposed*, and it reaches the report only through the tester's approval. Questionnaires never create findings. If there are no findings, the tester must state that the test is completed before the report can be exported. |
| 3 | ISRA findings are wrong and ignore application criticality | Application criticality (Appendix 2 valuation, Crown Jewel rules) and control compliance are computed by **deterministic Python rules**, not by the LLM. The LLM only drafts risks for controls that the rules marked Non-Compliant (or routed for review), and it receives the criticality. Every finding needs analyst approval. Missing answers stay "unknown"; they are never treated as "No" or turned into findings. |
| 4 | Only one Excel file can be uploaded | Any number of files can be uploaded per assessment (xlsx, xlsm, csv, pdf, docx, images), each with a role (business questionnaire, technical questionnaire, BRD, minutes, VA report…). Facts keep citations to the exact source block. |

**Images are read by OCR** with the bank's multimodal model (`MULTIMODAL_LLM_ID`) in the first processing step,
*Read images (OCR)*: uploaded screenshots and diagrams, scanned PDF pages (no text layer), and images inside PDF,
Word and Excel files. The model only transcribes; the text becomes ordinary cited evidence that keeps the role of its
document, so the rules above still hold (text read from a questionnaire screenshot never becomes a PT finding).
Facts and PT candidates that rest only on OCR text are marked *read by OCR* so they are checked against the image.
The CR Summarizer and BRD Gap Detector also OCR scanned PDF pages; their prompts are unchanged.

## Processing flow

```
upload (n files, roles) -> parse to cited blocks -> OCR of images/scanned pages (vision model) -> LLM1 facts
   -> LLM2 answers -> Python rules (valuation, controls) -> LLM3 risks (only for gaps) -> analyst review (audit trail)
   -> gates -> frozen snapshot -> Word export
PT: upload -> OCR -> LLM1 facts -> candidates (tester sources only) -> tester confirm/reject -> LLM2 scope/tools/drafts
   -> tester review & ratings -> gates -> Word export
```

The models are called only through the Dataiku **LLM Mesh**: the text model `GENERATION_LLM_ID` does all the reasoning, and
the vision model `MULTIMODAL_LLM_ID` only transcribes images (OCR). Document text and images are passed to the
model as untrusted evidence: every prompt says so, and every output is validated against the known fact and block ids.
Model reasoning (`<think>`) is discarded. Request content is never logged.

## Architecture

`docs/architecture.html` is a one-page, high-level architecture overview. It covers the system diagram, the ISRA and PT flows, the CR and BRD tools, the components, the stored data, the guardrails and deployment. Open it in a browser.

## Repository layout

```
dataiku/project_lib/python/cisd/   -> Dataiku project library  (Libraries > python/cisd)
    config.py         settings, roles, rating scales, ruleset version
    storage.py        managed-folder store (local folder when CISD_LOCAL_STORE is set)
    llm.py            LLM Mesh adapter, JSON extraction, bounded retries
    ingest.py         xlsx/csv/docx/pdf -> cited blocks; images -> assets
    ocr.py            OCR step: images, scanned PDF pages, embedded images -> cited blocks (vision model)
    facts.py          LLM1 fact extraction + merge/conflicts
    service.py        assessments, access control, documents, jobs, metadata, export
    edits.py          analyst/tester edits (audited; the reason is optional)
    pipelines.py      background stages
    docx_engine.py    in-place Word template filling
    tools.py          CR summarizer + BRD gap detector (original prompts); results saved in cr_summaries/, gap_analyses/
    isra/             catalogue, answers (LLM2), rules, risk (LLM3), export
    pt/               pipeline (candidates, scope, drafting, aggregation), export
dataiku/webapp/      body.html, style.css, app.js, backend.py  -> the four tabs of the webapp
local_dev/           run_local.py (local server), mock_llm.py, make_samples.py, templates
tools/               install_library.py (one-step install/update on Dataiku), verify_library.py, make_manifest.py
tests/               e2e_local.py and export tests
```

## Deploying in Dataiku DSS

1. **Code environment**: use the existing **P311** env (Python 3.11). It already contains everything the
   workbench needs, so nothing has to be installed:

   | Library | Version in P311 | Used for |
   |---|---|---|
   | python-docx | 1.2.0 | Word templates (read/fill), DOCX parsing |
   | openpyxl | 3.1.5 | Excel questionnaires (values, formulas, merged cells, validations) |
   | lxml | 6.1.1 | Word XML (content controls, charts, TOC) |
   | PyMuPDF | 1.26.0 (imported as `pymupdf`) | PDF text/tables, image detection |
   | pdfplumber | 0.11.10 | PDF fallback, CR summarizer PDF text |
   | pandas | 2.3.3 | CR/BRD tools spreadsheet text |
   | pillow | 11.3.0 | image sizes for screenshots |
   | Flask / Werkzeug | 3.1.3 / 3.1.8 | webapp backend |

   **Package conflicts in P311 (already handled in `cisd/compat.py`):**
   * `fitz==0.0.1.dev2` is an unrelated package (it is what pulls in nipype, nibabel and pyxnat). It overwrites
     PyMuPDF's legacy `fitz` module, so `import fitz` can fail or return the wrong library. The workbench imports
     PyMuPDF as **`pymupdf`** and never depends on `fitz`. If you can, remove `fitz` from the env.
   * `docx==0.2.4` is a legacy library that installs a `docx.py` module next to python-docx. python-docx still wins
     on import; the workbench verifies this at start-up and fails with a clear message if it ever does not.
   * The full frozen list of the P311 env, a minimal list and a checker are in `env/` (see `env/README.md`).
   * Check with `python tests/test_env_compat.py` (run from a notebook or the code env), or open
     the diagnostics page (open the webapp with `#admin` added to its address; the *Diagnostics* tab appears).
   * OCR uses the multimodal LLM Mesh model, so `docling` / `rapidocr` are not needed. OCR needs PyMuPDF (to render
     scanned pages) and Pillow (to convert/scale images), and Dataiku 13 or later (images in LLM Mesh messages).
2. **Project library**: use the installer (see *Updating the code* below): it writes `python/cisd` for you.
   By hand: in *Libraries*, create the folder `python/cisd` and copy in the content of
   `dataiku/project_lib/python/cisd`, keeping the `isra/` and `pt/` subfolders and their `__init__.py` files.
3. **Managed folder**: create a managed folder named **`cisd_workbench`** on bank-approved storage. If you use
   another name or id, update `SETTINGS["managed_folder"]`. Upload the approved Word templates into the folder, either
   as `templates/TEMPLATE_ISRA.docx` and `templates/TEMPLATE_PT.docx`, or with their original names at the top of the
   folder (e.g. `TEMPLATE_APPLICATION_Information Security Risk Assessment Report_V0.1.docx`): files whose name
   contains "template" and "Information Security Risk Assessment" / "Penetration" are found automatically.
4. **LLM**: ids have the form `openai:<connection name>:<model>`. They are the two constants at the top of `config.py`:
   `GENERATION_LLM_ID = "openai:Nutamix_GPU:qwen3-32b"` and
   `MULTIMODAL_LLM_ID = "openai:qwen3-6-35b-a3b-fp8:qwen36-35b-a3b-fp8-1"`. To override without editing code set the project
   variables `cisd_llm_id` / `cisd_multimodal_llm_id` (*Project → Variables*). The *Diagnostics* tab (add `#admin` to the URL) has a
   *Test LLM connection* button that tests both models and lists the ids the project can use.
5. **Access (test phase)**: `SETTINGS["open_access"]` is `True`, so every signed-in user can open and edit every
   assessment and there is no Administration page. For production set it to `False`: access is then limited to the
   owner, the members added later with the *Access* button (the *New assessment* form has no Members field), and the logins in `service.ADMIN_USERS`.
   There is no reason box anywhere in the UI; the audit trail records who, what and when. `edits._need_reason` is the single
   place to require reasons again. Every assessment tab has a *Skip this section* / *Next →* / *← Back* bar at the bottom.
6. **Webapp**: create a *Standard webapp* (with a Python backend) and paste:
   * `body.html` → **HTML** tab, `style.css` → **CSS** tab, `app.js` → **JS** tab
   * `backend.py` → **Python** tab, using the code environment from step 1.
   In the webapp settings, **do not** enable "require authentication" bypass. The backend identifies users with
   `get_auth_info_from_browser_headers`, so it needs authenticated access.
7. Start the backend and open the webapp.

### Updating the code (no copy-paste)

`tools/install_library.py` installs or updates the whole library, and the webapp's four tabs, from the repository ZIP.
Use it for every update instead of pasting files by hand.

1. On GitHub choose **Code → Download ZIP** (`CISD-main.zip`).
2. Upload the ZIP into the managed folder `cisd_workbench`.
3. In a Python notebook of the project, paste `tools/install_library.py` into a cell and run it. Keep the notebook;
   next time, upload the new ZIP and run the cell again.

What the installer does:
* **Checks before it writes.** Every file must be valid Python, and every import between the CISD modules must point
  at a module and a name that exist. A file pasted into the wrong place, for example the PT export code in
  `isra/export.py`, is reported with its file and line, and nothing is written.
* **Writes and confirms.** It writes only the files that differ, then reads every file back to confirm Dataiku
  holds the repository version.
* **Updates the webapp.** It updates the tabs of the webapp whose backend imports `cisd`, then restarts its backend.
* **Keeps backups.** Every replaced version is saved under `_install_backups/<date-time>/` in the managed folder.
* **Never deletes.** Library files that are not in the ZIP are only listed.

Set `DRY_RUN = True` at the top to see the changes without making them. A restart stops any analysis that is
running at that moment.

### Access and data handling

* Each assessment has an owner and a list of members. No one else can open it or its documents; the backend
  enforces this on every route.
* Originals, extracted blocks, state, the audit log (`audit.jsonl`), frozen snapshots and exports are kept under
  `assessments/<id>/` in the managed folder. Data is sent only to the configured LLM Mesh model.
* Exports: a **DRAFT** can be produced at any time and carries a banner plus "Pending review" markers. A **REVIEWED**
  export requires every blocking gate to be cleared, for example: findings approved, criticality final,
  conflicts resolved, QA checklist complete (ISRA), and ratings, tools and scope confirmed (PT).

## Running locally (development only)

The approved BSF Word templates are **not stored in this repository** (it is public and they are internal
documents). Copy them to `local_dev/TEMPLATE_ISRA.docx` and `local_dev/TEMPLATE_PT.docx` before running the local
server or the export tests; `.gitignore` keeps them out of git.

This uses the deterministic mock LLM and **hypothetical** sample documents. Do not use real bank documents locally.

```bash
pip install "Flask==3.1.3" "openpyxl==3.1.5" "python-docx==1.2.0" "lxml==6.1.1" "pandas==2.3.3" "pdfplumber==0.11.10" "PyMuPDF==1.26.0" "pillow==11.3.0"
```

```bash
python local_dev/make_samples.py
```

```bash
python local_dev/run_local.py --port 8100
```

Open http://127.0.0.1:8100. To test access control as another user, send the `X-Local-User` header.

Tests:

```bash
python tests/e2e_local.py
```

```bash
CISD_LOCAL_STORE=/tmp/cisd_store python tests/test_pt_export_modes.py
```

`e2e_local.py` covers:

* multi-file upload
* the ISRA flow to a reviewed export
* an unanswered questionnaire producing no findings
* the PT separation between questionnaire and tester evidence (a vulnerability mentioned in a scope questionnaire
  never becomes a candidate)
* access control
* the CR and BRD-gap jobs

Set `CISD_EMPTY_QUESTIONNAIRE=<blank questionnaire.xlsx>` to also run the empty case on a real blank questionnaire.

## Known template points (kept as approved; flagged at export)

* **PT**: the Introduction refers to the methodology as "section 3", but the heading is numbered 7. The appendix
  scale uses "Critical" where the tables use "Very High". The text is kept, and a warning is shown.
* **ISRA**: the summary count table uses "Very High", while the chart and the detail dropdown use "Critical". The
  detail table prints "Critical" for Very High (`config.DETAIL_SEVERITY_LABEL`).
* Page numbers in the table of contents are refreshed when the document is opened in Word, which asks to update
  fields. LibreOffice shows cell-level dropdown controls with extra placeholder text; Word shows them correctly.

## Items for CISD to confirm

* The impact/likelihood rubric (NIST SP 800-30 based) and the PT severity criteria in `config.py` are **provisional**.
  They are marked as provisional in the prompts and need CISD sign-off.
* The PT recommendation catalogue starts from a small seed. New entries are added only through *proposal* and
  then administrator *approval*.
