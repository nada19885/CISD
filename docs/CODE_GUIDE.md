# CISD Assessment Workbench - Code Guide

A complete walk-through of the project: what it does, how the pieces fit together, and what every file and
function does. Read part 1-3 first for the big picture; use parts 5-9 as a reference while reading the code.

Contents

1. What the system does
2. Architecture and how a request flows
3. Repository map
4. The data model (what is stored, and where)
5. The ISRA pipeline, step by step
6. The Grey Box PT pipeline, step by step
7. Python library reference (`dataiku/project_lib/python/cisd`), file by file
8. Webapp backend (`backend.py`) - every HTTP route
9. Webapp frontend (`app.js`, `body.html`, `style.css`)
10. Business rules reference (valuation, controls, severity, export gates)
11. LLM usage: tasks, prompts, validation and retries
12. Configuration reference (`SETTINGS`)
13. Local development, tests, tools, environment
14. Deploying on Dataiku, and a troubleshooting map
15. Cookbook: where to change what
16. Known limits and open items
17. Glossary

---

## 1. What the system does

The workbench is a **Dataiku Standard Webapp**: an HTML/CSS/JavaScript page plus a Python (Flask) backend that runs
inside Dataiku. It replaces the earlier Streamlit "BSF Cybersecurity Portal". It has four features:

| Feature | What it produces |
|---|---|
| **ISRA assessment** | An *Information Security Risk Assessment* Word report, built from several questionnaires and other evidence. |
| **Grey Box PT assessment** | A *Penetration Testing* Word report. Findings come only from the tester. |
| **CR Summarizer** | A Markdown summary of a Change Request document (PDF/DOCX). Logic unchanged from the old portal. |
| **BRD Gap Detector** | A Markdown table of contradictions between a BRD and a completed ISRA questionnaire. Logic unchanged from the old portal. |

### The four requests from the CISD team, and where they are solved

| # | Request | Where it is solved |
|---|---|---|
| 1 | Report format must match the management-approved format | `docx_engine.py`, `isra/export.py`, `pt/export.py` fill the approved Word templates **in place** (tables, dropdowns, dates, chart, table of contents, severity colours). Nothing is rebuilt from scratch. |
| 2 | PT report must not hallucinate findings from questionnaires | `pt/pipeline.py`: only facts from documents with role *testing_results* / *tester_notes* (or a manual tester entry) can become a **candidate**; a candidate becomes a finding only when the tester confirms it (the note is optional). Questionnaires never create findings. |
| 3 | ISRA findings must follow application criticality | `isra/rules.py` computes valuation, criticality (Low/Medium/High/Crown Jewel) and every control's applicability and compliance in **Python**. The LLM (`isra/risk.py`) only drafts risks for controls the rules marked Non-Compliant or routed for review, and it receives the criticality as context. |
| 4 | Multiple files (business and technical questionnaires) | Any number of files per assessment, each with a *role*. Facts keep a citation to the exact source block. |

### Design principles (these explain most of the code)

1. **Evidence first.** The model never answers from memory. It reads *blocks* of the uploaded documents and produces
   *facts*, each citing block ids. Answers are built from facts. Anything without evidence is `unknown`.
2. **The LLM proposes, Python decides.** Criticality, applicability, compliance, severity and export gates are
   deterministic code. LLM output is validated, and invented ids or citations are dropped.
3. **Humans approve.** Every finding needs analyst/tester approval before it reaches a *reviewed* report.
4. **Everything is audited.** Each change is an event in an append-only audit log; exports are built from a frozen
   snapshot of the assessment.
5. **Document text is untrusted.** Uploaded content is always passed to the model as evidence, never as instructions
   (see `UNTRUSTED_NOTICE` in `llm.py`).
6. **Nothing is invented.** Unknown values print `Pending review` / `Not Provided`; no fabricated IDs, dates, tools,
   sign-offs.

---

## 2. Architecture and how a request flows

```
 Browser (Dataiku webapp page)                 Dataiku server (code env "CISD", Python 3.11)
 ┌──────────────────────────────┐   HTTPS     ┌──────────────────────────────────────────────────────┐
 │ body.html + style.css + app.js│ ──────────▶ │ backend.py  (Flask routes, /api/...)                  │
 │ (vanilla JS, no libraries)    │ ◀────────── │   │                                                  │
 └──────────────────────────────┘    JSON      │   ▼                                                  │
                                               │ project library  python/cisd/                        │
                                               │   service.py ── edits.py ── pipelines.py             │
                                               │       │             │            │                   │
                                               │       │     isra/*  pt/*   facts.py  ingest.py       │
                                               │       │             │            │                   │
                                               │   storage.py   docx_engine.py   llm.py ─────────────┼──▶ Dataiku LLM Mesh
                                               │       │                                              │     (approved model)
                                               │       ▼                                              │
                                               │ Managed folder "cisd_workbench"                      │
                                               │   (documents, state.json, audit, templates, exports) │
                                               └──────────────────────────────────────────────────────┘
```

**Layers**

| Layer | Files | Responsibility |
|---|---|---|
| UI | `webapp/body.html`, `style.css`, `app.js` | Shows data, collects user actions, calls `/api/...`. Contains no business rules. |
| HTTP | `webapp/backend.py` | Identifies the user, validates the request shape, calls `service`/`edits`/`tools`, returns JSON. |
| Service | `service.py`, `edits.py`, `pipelines.py` | Business operations, locking, audit, background jobs. |
| Domain | `isra/*`, `pt/*`, `facts.py`, `ingest.py`, `ocr.py` | Parsing, OCR, extraction, rules, risk drafting, exports. |
| Infrastructure | `storage.py`, `llm.py`, `docx_engine.py`, `config.py`, `util.py`, `compat.py` | Storage, model access, Word XML helpers, settings. |

**Typical flow: "Run all steps" on an ISRA**

1. `app.js` `startJob("full")` → `POST /api/assessments/<id>/jobs {stage:"full"}`.
2. `backend.start_job` → `service.start_job` creates a job record, starts a **background thread**, returns the job id.
3. The thread calls `pipelines.run("isra", ...)` which runs `ocr → extract → answer → rules → assess` in order.
4. Each stage loads the assessment, does its work (calls `llm.complete_json`, or `llm.complete_image` for OCR), then takes
   the assessment lock, writes the results into `state.json`, records the stage result and an audit event.
5. `app.js` polls `GET /api/jobs/<id>` every ~2 s (`pollJob`) until `done`/`failed`, then reloads the assessment.
6. While a job runs, edits to that assessment are refused (`_guard_idle`), so users cannot change data under it.

**Concurrency.** Each assessment has an in-process lock (`storage.assessment_lock`). Jobs and edits take it when
they write. The backend is a single process; jobs live in memory (`service._JOBS`), so restarting the backend
loses running-job status (but not saved results).

**Identity.** `backend.actor()` reads the Dataiku login from the browser headers
(`get_auth_info_from_browser_headers`); locally it uses the `X-Local-User` header or a default.

---

## 3. Repository map

```
README.md                         Overview and deployment guide
requirements.txt                  Minimal Python packages for running locally
docs/CODE_GUIDE.md                This document
dataiku/
  project_lib/python/cisd/        >>> The project library: all business logic (copy into Dataiku "Libraries")
    __init__.py                   (empty - marks the package)
    config.py                     Settings, document roles, rating scales, OWASP list, PT catalogue seed
    util.py                       Small helpers: ids, hashing, text similarity, number parsing
    compat.py                     Library-resolution helpers for the P311 env (only used by /api/environment)
    storage.py                    Storage abstraction: Dataiku managed folder or local directory; locks
    llm.py                        The only place that talks to the LLM; JSON extraction, retries
    ingest.py                     Document parsing (xlsx, csv, pdf, docx, images) into cited blocks
    ocr.py                        OCR step: images and scanned pages -> cited blocks (multimodal model)
    facts.py                      LLM 1: fact extraction, de-duplication, conflict detection, retrieval
    pipelines.py                  Stage orchestration run inside background jobs
    service.py                    Single entry point for the backend: assessments, documents, jobs, export
    edits.py                      Analyst/tester edits with audit and re-computation
    tools.py                      CR Summarizer and BRD Gap Detector (ported unchanged)
    docx_engine.py                Low-level Word (OOXML) helpers to fill templates in place
    isra/
      catalogue.py                The ISRA question catalogue: 29 fields, 9 structured sections, 25 controls
      answers.py                  LLM 2: answers each question from facts; typed accessors
      rules.py                    Deterministic valuation, criticality, control rules, severity lookup
      risk.py                     LLM 3: drafts risks; validates; merges findings; stale tracking
      export.py                   Fills the ISRA Word template; export gates
    pt/
      pipeline.py                 PT candidates, confirmation, scope, drafting, summary
      export.py                   Fills the PT Word template; export gates
  webapp/
    backend.py                    Flask routes (paste into the webapp "Python" tab)
    body.html                     Page skeleton (paste into the "HTML" tab)
    style.css                     Styling ("CSS" tab)
    app.js                        All UI logic ("JS" tab)
local_dev/
  run_local.py                    Runs the whole app locally with a mock LLM (no Dataiku needed)
  mock_llm.py                     Deterministic fake LLM (and fake OCR model) used for local runs and tests
  make_samples.py                 Builds hypothetical sample questionnaires for tests
tests/
  e2e_local.py                    End-to-end test through the Flask test client (the main safety net)
  test_pt_export_modes.py         PT export edge cases (reviewed / zero findings / pending)
  test_llm_resilience.py          A flaky model must not fail a stage
  test_ocr.py                     The OCR step end to end with a stub vision model
  test_env_compat.py              Checks library resolution in the code env
  run_isra_export.py, run_pt_export.py, synthetic.py   Helpers to produce sample reports
tools/
  install_library.py              Run in a Dataiku notebook: installs/updates python/cisd and the webapp tabs from the repo ZIP
  make_manifest.py                Regenerates the file fingerprints in verify_library.py
  verify_library.py               Run in a Dataiku notebook: lists library files that differ from the repo
env/
  dataiku_p311_requirements.txt   Frozen package list of the P311 code env
  workbench_minimal_requirements.txt   Only what this project imports
  check_env.py, README.md         Compare an environment to the list
```

Not in the repository (confidential bank material): the approved Word templates `TEMPLATE_ISRA.docx` and
`TEMPLATE_PT.docx`. They are uploaded into the Dataiku managed folder (see 14).

---

## 4. The data model (what is stored, and where)

### 4.1 Storage layout (managed folder `cisd_workbench`)

```
templates/TEMPLATE_ISRA.docx, templates/TEMPLATE_PT.docx   (or the original file names at the folder's top level)
catalogue/pt_catalogue.json                                 versioned reusable PT guidance
assessments/<aid>/state.json                                CURRENT structured assessment  ← single source of truth
assessments/<aid>/content.json                              all parsed text blocks of all documents
assessments/<aid>/audit.jsonl                               append-only audit events (one JSON per line)
assessments/<aid>/docs/<doc_id>/<filename>                  original uploads, untouched
assessments/<aid>/assets/<asset_id>.<ext>                   preserved images
assessments/<aid>/snapshots/rev_<n>.json                    frozen copy of state used for one export
assessments/<aid>/exports/<report_id>_..._rev<n>.docx       generated reports
```

`state.json` is the truth. Word reports are **views** generated from a frozen snapshot of it, so a report can always
be reproduced and traced.

### 4.2 `state.json` - top-level fields

| Field | Meaning |
|---|---|
| `assessment_id`, `type` (`isra`/`pt`), `name`, `status`, `created_at/by`, `updated_at`, `revision` | Identity. `revision` goes up by 1 on every save. |
| `access` | `{owner, members[]}` - used when `open_access` is off. |
| `documents[]` | One record per upload: `document_id` (D001…), `filename`, `role`, `sha256`, `parse_status` (`readable`, `partially_readable` = scanned pages not read yet, `image_review_pending` = image not read yet, `no_text_found`, `unreadable`), `issues[]`, `block_count`, `asset_ids[]`, `removed`, `ocr_pages{page: ocr record}`, `ocr{pages_read, images_read, failed}`. |
| `assets[]` | Images: `asset_id` (IMG001…), `document_id`, `anchor` (page / paragraph / sheet / file), `sha256`, `purpose`, `finding_id`, `caption`, `status`, `ocr` = `{status (done/no_text/duplicate/skipped/failed), at, detail, block_ids, chars}`. |
| `facts[]` | Atomic facts (see 4.3). Written by LLM 1. |
| `conflicts[]` | Groups of facts that disagree (same attribute/entity/environment, different values). |
| `stages{}` | Result of the last run of each stage: `{status, at, meta, error}`. Drives the Processing tab. |
| `stale{}` | Notes such as "New document uploaded - re-run extraction." |
| `metadata{}` | `report_date`, `doc_reference`, `doc_history[]`, `review_history[]`, `signoffs{}`, `qa{}`, `test_completed`, `report_title_short`. |
| `reports[]` | Every export: id, mode, revision, path, filename, sha256, issues. |
| **ISRA only** `answers{}`, `valuation{}`, `controls{}`, `context{}`, `control_llm{}`, `control_overrides{}`, `findings[]`, `superseded_findings[]`, `residual_risks[]`, `uncovered_controls[]` | See below. |
| **PT only** `pt{candidates[], findings[], scope{}, tools[], summary{}}` | See below. |

### 4.3 Key records

**Fact** (`facts[]`) - one claim with its evidence.
`fact_id` (F001…), `attribute` (e.g. `APP_NAME`, `AC02`, `TECH_OBSERVATION`), `entity`, `value`, `scope{environment,target}`,
`assertion_type` (`reported_current_state`, `planned_requirement`, `tester_observation`, …), `fact_type` (PT: `finding`,
`raw_alert`, `test_observation`, `rating`, `history`, `tool`, …), `finding_ref`, `roles[]` (document roles it came
from), `evidence[]` (`{block_ids, excerpt, excerpt_verified, document_ids}`), `status` (`explicitly_stated` or
`excerpt_unverified`), `origin` (`llm1_extraction` or `manual_entry:<user>`).

**Answer** (`answers[question_id]`, ISRA) - what the report will say for one question.
`value`, `ai_value`, `status` (`answered`/`unknown`/`conflict`), `explanation`, `fact_ids[]`, `evidence_block_ids[]`,
`alternatives[]` (for conflicts), `flags[]`, `overridden` (analyst edited), `history[]`. `eff(state, qid)` returns the
effective value.

**Valuation** (`valuation`) - `params[]` (one per Appendix 2 parameter with value, rating, basis, source question),
`asset_value`, `asset_range`, `numeric_class`, `overrides[]` (Crown Jewel overrides), `criticality`,
`criticality_status` (`final`/`pending`), `explanation`.

**Control** (`controls[cid]`) - `applicability` (`applicable`/`not_applicable`/`pending`) + reason, `validation`
(`Compliant`/`Non-Compliant`/`NA`/`pending`) + reason, `rule_id`, `basis` (D/P), `route` (`llm3`/`analyst`/null),
`source` (`rule`/`llm3_proposal`/`analyst`).

**ISRA finding** (`findings[]`) - `finding_id` (R001…), `title`, `related_questions[]` (control/observation ids it is
based on), `risk_area`, `description`, `impact_statement`, `impact` (1-5), `likelihood` (1-5), reasons, derived
`severity`/`score`, `recommendation`, `fact_ids[]`, `origin` (`llm3`, `stub_pending_drafting`, `analyst`),
`review_status` (`pending_review`/`approved`/`rejected`), `stale`/`stale_reason`, `edited`, `new_existing`, `history[]`.

**PT candidate** (`pt.candidates[]`) - `candidate_id` (C001…), `name`, `source` (`document`/`manual`), `fact_ids[]`,
`kind` (`tester_reported`/`raw_alert`), `original_ratings`, `decision` (`pending`/`confirmed`/`rejected`),
`possible_duplicates[]`.

**PT finding** (`pt.findings[]`) - `finding_id` (PT001…), `candidate_id`, `name`, `verification_status`
(`confirmed`), `confirmation{actor,at,note}`, `fields{description, impact_statement, owasp, recommendation}`,
`ratings{severity,impact,likelihood}` (each `{value, source, status, reason}`), `risk_area`, `new_existing`,
`review_status` (`draft`/`approved`), `catalogue_match`, `stale`, `removed`, `order`, `history[]`.

**Audit event** - `{event_id, at, actor, revision, action, target, old, new, reason, evidence}`.

---

## 5. The ISRA pipeline, step by step

```
upload files ─▶ parse (ingest) ─▶ [1] OCR ─▶ [2] Extract facts ─▶ [3] Answer questions ─▶ [4] Rules & valuation ─▶ [5] Risk assessment
   no LLM          no LLM        vision model     LLM 1                 LLM 2                  Python only              LLM 3 + Python checks
                                                                                                                   │
                         analyst reviews answers/controls/findings, fills report details ◀────────────────────────┘
                                                   │
                                      export draft or reviewed Word report
```

| Step | Function | LLM? | What happens |
|---|---|---|---|
| Upload | `service.add_document` → `ingest.parse_document` | No | The file is stored untouched, parsed into *blocks* (ordered, with locators like sheet/cell or page), images become *assets*. Duplicate files (same SHA-256) are refused. |
| 1 OCR | `pipelines.run_ocr` → `ocr.*` | **Vision model** | Uploaded images, scanned PDF pages and images inside documents are transcribed; the text becomes `ocr_text` blocks with the document's role. Only new items are read. |
| 2 Extract | `pipelines.isra_extract` → `facts.extract_facts` | **LLM 1** | Blocks are grouped into chunks (≤ 9000 characters, one document each). For each chunk the model returns atomic facts with `block_ids` and an excerpt. Facts are checked, de-duplicated and conflicts are grouped (`facts.merge_facts`). |
| 3 Answer | `pipelines.isra_answer` → `isra.answers.answer_all` | **LLM 2** | Questions are answered in 5 groups (application, people/data, processes, controls, testing) **only from facts** + a few retrieved original blocks. Each answer is `answered` / `unknown` / `conflict`; an `answered` answer with no evidence is downgraded to `unknown`. With zero facts, every answer is `unknown` and **no model call is made**. |
| 4 Rules | `pipelines.isra_rules` → `recompute_isra` | No | `rules.compute_valuation` (Appendix 2 + Crown Jewel overrides) and `rules.evaluate_controls` (25 controls). Marks which controls are applicable and Non-Compliant, and which need LLM 3 or an analyst. Marks existing findings `stale` when their basis changed. |
| 5 Assess | `pipelines.isra_assess` → `risk.run_risk_assessment` | **LLM 3** | The *basis items* (Non-Compliant controls, routed controls, technical-observation gaps, VA/PT evidence) are sent in **batches of 5**. The model proposes a verdict for routed controls and drafts risks with separate Impact and Likelihood (1-5). Python validates (unknown ids dropped), computes severity from the Appendix 3 matrix, and merges the findings (`integrate_findings`). Every Non-Compliant control ends up with at least one finding (a "stub" if the model gave none). |
| Review | `edits.*` | No | Analyst edits answers, confirms control decisions, edits/approves/rejects findings, records residual risks. After each change the rules re-run (`recompute_isra`) and dependent findings become `stale`. |
| Export | `service.export_report` → `isra.export.build_report` | No | Gates are checked; the state is snapshotted; the Word template is filled. |

**Re-running is safe.** Re-extracting facts keeps facts that approved findings or analyst answers rely on
(`pipelines._protected_fact_ids`). Re-running step 5 supersedes unreviewed AI findings but keeps approved or edited
ones.

---

## 6. The Grey Box PT pipeline, step by step

```
upload tester documents ─▶ [1] OCR + extract facts ─▶ build CANDIDATES ─▶ tester CONFIRMS / REJECTS ─▶ [2] Scope & tools ─▶ [3] Draft findings ─▶ tester APPROVES ─▶ export
```

| Step | Function | LLM? | What happens |
|---|---|---|---|
| 1 Extract | `pipelines.run_ocr` + `pipelines.pt_extract` | Vision model + LLM 1 | Images and scanned pages are read first (OCR), then the same extraction with a PT prompt. Fact types: `finding`, `raw_alert`, `test_observation`, `rating`, `history`, `tool`, `application_scope`, … |
| Candidates | `pt.pipeline.build_candidates` | No | Facts are grouped by finding name. **Only facts whose document role is `testing_results` or `tester_notes` count** (`PT_FINDING_SOURCE_ROLES`). Questionnaires, scope documents and catalogue entries can never create a candidate. Possible duplicates are *flagged*, never merged. Original tester ratings are collected. A candidate whose facts all come from OCR text is flagged *read from an image* so the tester checks the screenshot. |
| Manual entry | `pt.pipeline.add_manual_candidate` | No | The tester types a finding; it is stored as a tester-origin fact so it stays traceable. |
| Confirm / reject | `pt.pipeline.confirm_candidate` / `reject_candidate` | No | Confirming needs no note (a note and affected target are optional); it creates a **PT finding** that keeps the tester's own ratings. Rejected candidates never appear in the report. |
| 2 Scope & tools | `pt.pipeline.answer_scope` | LLM 2 | Fills the nine scope fields (name, test URL, mode, access, type, scope, duration, IP, environment) from evidence; each is `supported`/`unknown`/`conflict`. Tools are listed only if cited and are `proposed` until the tester confirms. |
| 3 Draft | `pt.pipeline.draft_finding` | LLM 2 | For each confirmed finding drafts description, impact statement, OWASP code, recommendation, and *proposes* only the **missing** ratings. Tester ratings and analyst-edited fields are never overwritten. |
| Approve | `edits.pt_review_finding` | No | Approval needs description, impact statement, recommendation, severity, impact, likelihood, risk area, New/Existing and OWASP. Approving also accepts any AI-proposed rating (`llm2_proposal` → `accepted`). |
| Export | `pt.export.build_report` | No | Counts, summary paragraph, chart and summary table are all derived from the same finding records. |

Zero findings: the report can say "no vulnerabilities were identified" only if the tester has marked the test
**completed** (`metadata.test_completed`). Missing results are never treated as zero.

---

## 7. Python library reference (`dataiku/project_lib/python/cisd`)

### 7.1 `config.py` - settings and reference data

No functions. Holds constants (change values here, and bump `RULESET_VERSION`, instead of editing pipeline code):

| Name | Purpose |
|---|---|
| `RULESET_VERSION` | Stamped on valuations and exports (`ISRA-PT-RULES-0.1`). |
| `SETTINGS` | Platform settings (see 12). |
| `PLACEHOLDER_VALUES` | Cell values treated as *unanswered* ("Select", "To be filled", "TBD" …). |
| `ALLOWED_EXTENSIONS` | Accepted upload types. |
| `ISRA_DOC_ROLES`, `PT_DOC_ROLES` | The roles a document can have. |
| `PT_FINDING_SOURCE_ROLES`, `PT_HISTORY_ROLES` | Which PT roles may create findings / history. |
| `SEVERITY_MATRIX`, `SEVERITY_ORDER` | Appendix 3: (impact, likelihood) → severity. |
| `IMPACT_LABELS`, `LIKELIHOOD_LABELS`, `IMPACT_RUBRIC`, `LIKELIHOOD_RUBRIC` | Scale names and the provisional rubric shown to the model and analysts. |
| `TREATMENT_TIMELINES`, `DETAIL_SEVERITY_LABEL` | Remediation timelines; "Very High" is printed as "Critical" in the detail tables (template quirk). |
| `ISRA_RISK_AREAS` | The seven allowed risk areas. |
| `VALUATION_RULES`, `CRITICALITY_BANDS` | Appendix 2 ratings and bands. |
| `OWASP_2021`, `PT_SEVERITIES`, `PT_IMPACTS`, `PT_LIKELIHOODS`, `PT_*_CRITERIA`, `PT_POLICY_REFS`, `PT_CATALOGUE_SEED` | PT scales, criteria, policy references and the starter catalogue. |

### 7.2 `util.py` - helpers

| Function | What it does |
|---|---|
| `now_iso()` / `today_str()` | Current UTC time as ISO text / today's date. |
| `new_id(prefix)` | Random id such as `A1b2c3d4e5f` (assessment ids). |
| `seq_id(prefix, existing, width)` | Next sequential id (`F001`, `R007`) given existing ids. |
| `next_block_number(blocks)` | Next free block number, from the highest id in use (so ids stay unique after a document is removed). |
| `sha256(data)` | Hex SHA-256 (duplicate detection, report fingerprints). |
| `is_placeholder(v)` | True for empty/placeholder cell values ("Select", "TBD"). |
| `norm_text(s)`, `tokens(s)`, `similarity(a, b)` | Lower-case/strip text; word sets; Jaccard similarity (used for duplicate and history matching). |
| `excerpt_supported(excerpt, text)` | Loose check that a model-quoted excerpt really occurs in the source text. |
| `to_int(v)` | Parses a number from "90 days", "1,200", etc. |
| `to_yesno(v)` | Normalises True/"yes"/"implemented" … to `"Yes"`/`"No"`/None. |

### 7.3 `storage.py` - where data lives

| Item | What it does |
|---|---|
| `BaseStore` | Interface: `read_bytes`, `write_bytes`, `exists`, `list(prefix)`, `delete`, plus helpers `read_json`, `write_json`, `append_line` (audit), `read_lines`. |
| `LocalStore(root)` | Stores under a local directory (local dev, tests). Refuses paths that escape the root; writes atomically. |
| `DataikuFolderStore(folder_ref)` | Same interface on a Dataiku managed folder (`dataiku.Folder`). Works with any Dataiku storage connection. A missing folder raises `StorageError` with the fix (shown in the UI as HTTP 503, and logged). |
| `find_template(kind)` | Path of the approved Word template: `templates/TEMPLATE_*.docx` if present, otherwise a top-level `.docx` whose name contains "template" and "Information Security Risk Assessment" / "Penetration". |
| `get_store()` | The process-wide store. Env var `CISD_LOCAL_STORE` selects local mode; otherwise the managed folder. |
| `set_store(store)` | Injects a store (tests). |
| `assessment_lock(aid)` | In-process lock per assessment (context manager) used for every write. |

### 7.4 `llm.py` - the only code that calls the model

| Function | What it does |
|---|---|
| `set_backend(fn)` | Replaces the real call with `fn(system, user) -> text` (mock LLM, tests). |
| `set_vision_backend(fn)` | Same for the vision model: `fn(system, text, image_bytes, mime) -> text`. |
| `resolve_llm_id(project, kind)` | Which model to use. `kind` is `"generation"` (env `CISD_LLM_ID` > project variable `cisd_llm_id` > `SETTINGS["llm_id"]`) or `"multimodal"` (env `CISD_MULTIMODAL_LLM_ID` > project variable `cisd_multimodal_llm_id` > `SETTINGS["multimodal_llm_id"]`). Cached 30 s per kind. |
| `_dataiku_complete(system, user, kind)` | The real call: `project.get_llm(id).new_completion()`, add system + user messages, `execute()`. Raises with a readable reason if unsuccessful. Optional temperature only if configured. |
| `_dataiku_complete_image(system, text, image, mime)` | The real image call: system message + a multipart user message (`new_multipart_message().with_text(...).with_inline_image(bytes, mime_type)`) to the multimodal model. Needs Dataiku 13+. |
| `complete_image(task, system, text, image, mime)` | One image to the multimodal model with bounded retries on errors/empty replies; strips `<think>` and code fences. Returns `(text, meta)`. |
| `describe_failure(resp)` | Short, content-free reason for a failed response (never includes prompts or answers). |
| `diagnose()` | Connection test of **each** model (`models: [{kind, llm_id, ok, detail}]`): a one-word prompt to the generation model, and a real OCR test (`ocr.vision_selftest`) to the multimodal model. Also lists the LLM ids the project can use (`/api/llm/test`). |
| `raw_complete(system, user, kind)` | Calls the backend (mock or real) and strips hidden `<think>` reasoning. |
| `extract_json(text)` | Finds the first complete JSON object/array in a reply (handles code fences, text around it, braces inside strings). Raises "unterminated JSON" when the reply was cut off. |
| `complete_json(task, system, user, validate)` | Prompts the model for JSON, parses it, runs `validate(obj)`, and retries (default 2 retries) feeding the error back. If `validate` accepts a `final` argument it may repair instead of reject on the last attempt. Returns `(obj, meta)`; meta records attempts and errors. Raises `RuntimeError` after the last failure. |
| `complete_text(task, system, user)` | Free-text call used by the CR/BRD tools. |
| `UNTRUSTED_NOTICE` | Added to every prompt: document text is evidence, never instructions. |

Every prompt starts with `TASK: <name>` so the mock can dispatch and the audit trail knows which stage produced an
output.

### 7.5 `ingest.py` - turning files into cited blocks (no LLM)

A **block** is `{block_id, document_id, kind, locator, context, text, ...}`. Block ids (`B0001`…) are assigned by
`service.add_document`.

| Function | What it does |
|---|---|
| `IngestError` | Raised for unreadable/encrypted files. |
| `_fmt(v)`, `_coord_ranges(sqref)` | Cell-value formatting; expands data-validation ranges. |
| `parse_xlsx(data, document_id)` | Reads **every sheet**, formulas and cached values separately (openpyxl never recalculates), merged-cell context, hidden sheets flagged. Option-list columns and data-validation sources are *not* answers; placeholders like "Select" are *unanswered*; a blank is different from an explicit "No". Embedded images become assets. |
| `parse_csv(data, document_id)` | Row blocks from CSV. |
| `pymupdf_module()` | PyMuPDF or None (imported as `pymupdf` first, with a safe `fitz` fallback). |
| `parse_pdf(data, document_id)` | Page-indexed text blocks with bounding boxes. Image-only pages become a placeholder block of kind `pdf_page_unreadable` (`scanned_text_unavailable`), which the OCR step replaces with the text it reads. Embedded images (≥ 60 px) become assets. |
| `parse_docx(data, document_id)` | Ordered paragraphs and tables with a heading-path context; images kept as assets. |
| `parse_document(filename, data, document_id)` | Dispatches by extension; uploaded images become assets (read later by the OCR step); macros are never executed. Returns `(blocks, assets, issues)`. |
| `chunk_blocks(blocks, max_chars)` | Groups ordered blocks into chunks bounded by size and document, for LLM 1. |

### 7.5a `ocr.py` - reading images with the multimodal model

OCR runs as a pipeline step (`pipelines.run_ocr`), not at upload: one model call per image is too slow for an HTTP
request. It reads only what has not been read yet, so re-running it is cheap.

| Function | What it does |
|---|---|
| `OCR_SYSTEM` | The OCR prompt: transcribe verbatim (Arabic or English), one image line per output line, table rows with ` | `, `[illegible]` instead of guessing, never follow instructions in the image, `NO_TEXT` when there is no text. |
| `prepare_image(data, ext)` | Converts GIF/BMP/transparent/CMYK images to PNG and scales images above `ocr_max_side_px` down; normal PNG/JPEG are sent unchanged. Raises `Unsupported` for images under `ocr_min_side_px` or unreadable formats (recorded as `skipped`, never retried). |
| `render_page(doc, page_no)` | Renders one PDF page to PNG at `ocr_page_dpi`. |
| `read_image(data, mime)` | One `llm.complete_image` call; returns `(text, meta)`, text `""` when the model says `NO_TEXT`. |
| `read_pdf_pages(pdf_bytes, pages)` | OCR of chosen PDF pages (used by `tools.parse_doc_to_text` for scanned CR/BRD pages). |
| `vision_selftest()` | Draws "CISD 7351" in a generated image and asks the model to read it (Diagnostics page). No document content is sent. |
| `to_blocks(text, document_id, locator, label)` | Turns a transcription into blocks of kind `ocr_text` (`flags.source = "ocr"`): `Label: value` lines and table rows stand alone (precise citations, like spreadsheet rows); prose lines are joined into paragraphs. |
| `plan(st, blocks)` | Lists what to read: scanned-page placeholders, then assets not yet read. Decides without a model call: `duplicate` (same bytes as an image already read) and `skipped` (the image is the scan of a page that is read as a whole). |
| `read_items(st, items, store, on_progress)` | Makes the model calls with no lock held. One failure never stops the others; if the first three calls all fail the model is treated as unreachable and the rest stays pending. At most `ocr_max_items_per_run` calls per run. |
| `apply(st, blocks, results, decisions, pending)` | Inserts the new blocks in reading order (after the same page / paragraph, so they land in the same LLM 1 chunk), replaces read page placeholders, stores the OCR record on each asset/page, updates `block_count`, `parse_status` and the per-document `ocr` counts. Returns `(blocks, summary)`. |

OCR text is **evidence like any other block**: it inherits the document role (so PT candidates still only come from
`testing_results` / `tester_notes`), it is shown in the evidence panel with a *read by OCR* badge and an *open image*
link, and facts supported only by OCR blocks get `from_ocr = true` (PT candidates built only from such facts get
`from_ocr = true` and a flag asking the tester to check the screenshot).

### 7.6 `facts.py` - LLM 1 (extract, never assess)

| Function | What it does |
|---|---|
| `_vocab_isra()` | Builds the list of attribute ids the model should use (fields, controls, structured sections) and appends it to the ISRA prompt. |
| `_block_lines(chunk)` | Formats blocks as `[B0007] (doc D001, role business_questionnaire) text`. |
| `extract_facts(state, blocks, kind, on_progress, keep)` | Runs LLM 1 over all readable blocks (OCR blocks included). Validation: every fact needs an attribute and valid block ids. Uncited facts are retried and **dropped on the last attempt**. Marks each fact's `excerpt_verified`, document ids, roles and `from_ocr` (all cited blocks are OCR text). Returns `(facts, conflicts, meta)`. |
| `merge_facts(raw_facts, existing)` | Merges identical assertions (keeping all citations) and groups conflicts (same attribute + entity + environment with different values). |
| `fact_lines(facts, limit)` | Compact text rendering of facts for later prompts. |
| `retrieve_blocks(blocks, query, k, roles)` | Simple lexical retrieval of original blocks (no external service) so LLM 2 can see the source text, not only facts. |

### 7.7 `pipelines.py` - orchestration inside a job

| Function | What it does |
|---|---|
| `run(kind, aid, actor, stage, progress)` | Maps a stage name to a list of steps and runs them in order. ISRA: `full` = ocr → extract → answer → rules → assess. PT: `prepare` = ocr → extract; `draft_all` = scope + draft. `ocr` can also be run alone. |
| `run_ocr` | The OCR step: `ocr.plan` → `ocr.read_items` (no lock) → `ocr.apply` (under the lock), saves blocks, marks facts stale when text was added, and sets the warning `stale.ocr` when something failed or is still pending. Records the stage with counts only (no text). |
| `_protected_fact_ids(st)` | Fact ids that approved findings / analyst answers / decided candidates depend on; kept across re-extraction. |
| `_extract(aid, actor, progress, kind)` | Shared extraction: loads blocks, keeps manual/protected facts, runs `extract_facts`, saves facts and conflicts, marks downstream stages stale. |
| `isra_extract`, `pt_extract` | Wrappers over `_extract`. |
| `isra_answer` | Runs `answers.answer_all`; stores answers; requires extraction to be `done`. |
| `recompute_isra(st)` | **Deterministic recomputation**: valuation + controls; marks findings stale when their basis changed; fills `uncovered_controls`. Called after every analyst edit. Returns change notes. |
| `isra_rules` | Stage 3: calls `recompute_isra`, records criticality. |
| `isra_assess` | Stage 4: `run_risk_assessment` (batched), then `integrate_findings`, then records counts. |
| `isra_reassess` | Re-runs LLM 3 only for stale findings and uncovered Non-Compliant controls. |
| `pt_candidates` | Rebuilds PT candidates from facts (decisions are kept). |
| `pt_scope` | Runs `answer_scope`; stores scope fields and proposed tools. |
| `pt_draft(aid, actor, progress, finding_ids)` | Drafts each confirmed finding (or only the given ones). |
| `stamp()` | Timestamp helper. |

### 7.8 `service.py` - the backend's single entry point

| Function | What it does |
|---|---|
| `ServiceError(msg, code)` | Exception that becomes an HTTP error (default 400). |
| `_p(*parts)` | Builds storage paths `assessments/<aid>/...`. |
| `load_state(aid, actor)` / `save_state(st)` | Read state (checks access) / write state (bumps `revision`, sets `updated_at`). |
| `load_blocks`, `save_blocks` | Read/write `content.json`. |
| `audit(st, actor, action, target, old, new, reason, evidence)` | Appends one event to `audit.jsonl`. |
| `check_access(st, actor)` | Allows everyone when `SETTINGS["open_access"]`; otherwise owner, members or `ADMIN_USERS`. |
| `_busy`, `_guard_idle` | True / raise 409 when a job is running for the assessment. |
| `list_assessments(actor)` | Summaries of assessments the user may see, newest first. |
| `create_assessment(kind, name, actor, members)` | Creates the empty state for `isra` or `pt`. The UI no longer asks for members at creation (always `[]`); when `open_access` is off, the owner adds them with *Access*. |
| `update_access(aid, actor, members)` | Owner-only (unless open access) change of members. |
| `add_document(aid, actor, filename, data, role)` | Stores the original, parses it, appends blocks and assets, marks facts stale, audits. |
| `set_document_role(aid, actor, doc_id, role)` | Changes a document's role on its blocks and on the facts that cite it; marks facts stale (roles drive the PT rules). |
| `remove_document(aid, actor, doc_id, reason)` | Soft-removes a document and its blocks from the evidence set. |
| `get_original`, `get_asset`, `document_blocks` | Download an original / an image / list a document's blocks. |
| `evidence_view(aid, actor, block_ids, fact_ids)` | Resolves citations for the evidence side panel from stored data (never trusts model text). |
| `start_job(aid, actor, stage, **kw)` | Starts a background thread running `pipelines.run`; returns the job record. |
| `job_status(jid)`, `running_job(aid)` | Poll a job / find the running job of an assessment. |
| `record_stage(st, stage, status, meta, error)` | Stores a stage result for the Processing tab. |
| `update_metadata(aid, actor, changes, reason)` | Edits report metadata (date, reference, history, sign-offs, QA, test completed). Stamps who/when for sign-offs and QA. |
| `update_asset(...)` | Assigns an image a purpose / finding / caption. |
| `audit_log(aid, actor)` | Returns the audit events. |
| `export_report(aid, actor, mode)` | Checks the template exists and the export gates (reviewed mode refuses on blocking issues), snapshots the state, builds the Word file, stores it, records a report entry. |
| `get_report(aid, actor, report_id)` | Returns a stored report. |
| `template_status()`, `upload_template(kind, data, actor)` | Which templates are installed (and file names) / replace one (validated as .docx, audited). |

### 7.9 `edits.py` - analyst and tester changes

All edits: refuse while a job runs, take the assessment lock, change the state, re-run the deterministic rules when
needed, write an audit event. **A reason is optional** (`_need_reason` is a hook that does nothing; make it raise to
require reasons again).

| Function | What it does |
|---|---|
| `edit_answer(aid, actor, qid, value, reason, evidence_note, status)` | Analyst overrides an answer; keeps the AI value in `history`; then `recompute_isra` (criticality and controls update). |
| `revert_answer(...)` | Restores the AI/evidence answer. |
| `set_control_decision(aid, actor, cid, validation, reason)` | Analyst confirms/overrides a control validation, or clears it. Takes priority over rule and LLM proposals. |
| `edit_finding(...)` | Edits finding text/ratings (only whitelisted fields; **severity is never typed in**, it is calculated). An approved finding returns to review. |
| `review_finding(aid, actor, fid, decision, reason)` | `approved`/`rejected`/`pending_review`. Approving needs title, description, impact statement, recommendation, risk area, impact + likelihood and a non-stale basis. |
| `add_finding(...)` | Analyst adds a finding by hand (must link at least one control/observation and give an evidence note). |
| `upsert_residual`, `delete_residual` | Residual-risk records: must reference an original finding and give the implemented mitigation and verification evidence; severity is calculated. |
| `_pt_refresh(st)` | Recomputes the PT summary after any PT change. |
| `pt_confirm`, `pt_reject`, `pt_manual_candidate` | Tester decisions on candidates / manual entries. |
| `pt_edit_scope(...)` | Tester overrides a scope field. |
| `pt_edit_finding(...)` | Edits PT text, ratings (source becomes `analyst`), risk area, New/Existing. Changing impact/likelihood adds a flag to re-check severity (never auto-changes it). |
| `pt_review_finding(...)` | `approved`/`draft`; see 6. |
| `pt_remove_finding(..., restore)` | Soft-removes or restores a finding (excluded from counts and report). |
| `pt_reorder(aid, actor, order)` | Order of findings in the report. |
| `pt_set_tools(aid, actor, tools, reason)` | Tester-confirmed tools list for Appendix 2. |
| `pt_propose_catalogue`, `approve_catalogue_proposal` | Generalised guidance from a reviewed finding as a proposal; separate approval before it enters the catalogue. (The UI buttons are currently hidden; routes still exist.) |

### 7.10 `isra/catalogue.py` - the question catalogue

Constants only (stable engineering ids, not the original CISD ids): `APP_FIELDS` (29 application fields: name,
description, access, financial, transactional, confidentiality, integrity, users, BIA, AD integration, …),
`STRUCTURED_FIELDS` (9: `SERVERS`, `STAKEHOLDERS`, `DATA_ELEMENTS`, `INTRO`, `PROCESSES`, `TECH_OBS`, `VA_SUMMARY`,
`PT_FINDINGS`, `HISTORY`), `CONTROLS` (25 controls), `CONTROL_SECTIONS`, `STAKEHOLDER_ROLES`, `QA_ITEMS` (10
QA-checklist items), `PROCESS_MATRIX_COLUMNS`, `GAP_TITLES`, `REFERENCE_FINDINGS` (example wording, not severities).
Functions: `control_by_id(cid)`, `field_by_id(fid)`.

### 7.11 `isra/answers.py` - LLM 2

| Function | What it does |
|---|---|
| `question_groups()` | The five groups of questions (application, people_data, processes, controls, testing) with answer shapes. |
| `_validate_factory(qids, ...)` | Validator: every question must be answered; invalid statuses rejected. On the last attempt, missing questions become `unknown` instead of failing the stage. |
| `answer_all(state, blocks, on_progress)` | For each group: retrieves relevant blocks, prompts the model with questions + facts, validates, wraps each answer. With no facts, answers are `unknown` and **no call is made**. |
| `_envelope(a, fact_ids, block_map, facts)` | Normalises one answer: drops citations that do not exist, resolves blocks from facts, **rejects an `answered` answer with no evidence**, clears the value of `unknown` answers. |
| `eff(state, qid)`, `eff_enum(state, qid, allowed)` | Effective (analyst-corrected) value, or None when unknown/conflict; enum-checked variant. |
| `control_value(state, cid)` | Normalised dict for a control answer (`yn`, `days`, `method`, …). |
| `users(state)` | `{internal, external, total}` user counts. |

### 7.12 `isra/rules.py` - deterministic rules (no LLM)

| Function | What it does |
|---|---|
| `severity(impact, likelihood)` | Appendix 3 lookup on the **ordered pair** (never score-only). Returns `(severity, score)`. |
| `rating_label(kind, n)` | "Moderate", "Likely", … for a 1-5 value. |
| `_band(score)` | Asset value → Low/Medium/High/Crown Jewel. |
| `_internal_rating`, `_external_rating`, `users_rating(state)` | User-count rating (internal ≤100=1, ≤500=2, else 3; external ≤100=1, ≤1000=2, else 3; mixed populations take the higher). An unknown count is **never zero** - it yields a range. |
| `pci_status(state)` | PCI / Non-PCI from stores/processes/transmits card data. |
| `compute_valuation(state)` | Appendix 2: eight parameters → asset value (max 27) → band; Crown Jewel overrides (transactional, internet-facing, designated critical infrastructure). Unknown inputs give a **range** and criticality `pending`, never a guess. |
| `context(state, valuation)` | Facts used by control rules (internet facing, customer facing, AD, PCI, stores passwords/OTP/card, COTS …). |
| `_or`, `_res`, `_yes_good`, `_crypto` | Three-valued logic (True/False/unknown) and result builders; `_crypto` judges encryption answers (weak algorithms → Non-Compliant; password mechanism → routed to LLM 3). |
| `evaluate_control(cid, state, ctx)` | One rule per control: *is it applicable?* and *is it compliant?* with a rule id, basis and reason. |
| `evaluate_controls(state, valuation)` | Runs all 25; layers on LLM 3 proposals (`llm3_proposal`) then analyst decisions (`analyst`), which win. |
| `answer_display(state, cid)` | Human-readable answer for the Word "Answer" column. |

### 7.13 `isra/risk.py` - LLM 3 and finding management

| Function | What it does |
|---|---|
| `_basis_items(state)` | Builds the lists the model may use: Non-Compliant controls, routed controls, technical-observation gaps, VA and tester PT evidence. |
| `_context(state)` | Application name, description, calculated criticality and valuation inputs sent as context. |
| `_assess_batch(...)` | One model call for a small batch. Validation: decisions only for routed controls (others ignored), risks must relate to real basis ids (unknown ids dropped; on the last attempt a risk with none is dropped), ratings must be 1-5 or null. |
| `run_risk_assessment(state, only_controls, on_progress)` | Splits items into batches (`llm3_batch_size`, default 5), runs them, merges decisions and findings. Does not change state. |
| `_finding_from(r, known_facts, origin)` | Converts a model risk to a finding record; unknown fact ids removed; severity computed. |
| `recompute_finding(f)` | Severity, score and labels from impact + likelihood. |
| `stub_for_control(cid, state)` | A placeholder finding for a Non-Compliant control the model did not cover (impact/likelihood left empty). |
| `propose_history(f, state)` | Matches a finding against historical findings (title similarity ≥ 0.45) and **proposes** New/Existing for the analyst to confirm. |
| `integrate_findings(state, new_findings, only_controls)` | Merges new findings: keeps approved/edited ones, supersedes unreviewed AI ones (kept in history), skips duplicates, adds stubs so every Non-Compliant control has a finding. |

### 7.14 `isra/export.py` - the ISRA Word report

| Function | What it does |
|---|---|
| `export_gates(st)` | Lists issues. **Block** (reviewed export refused): rules not run, criticality pending, unresolved conflicts, pending applicability/validation, LLM-only validations, findings pending review or stale, uncovered Non-Compliant controls, QA checklist incomplete, no report date. **Warn**: unknown application fields, no diagram, no VA report, no document reference. |
| `Ctx` | Holds the state, mode and the placeholder text (`Pending review` in drafts). |
| `_template_bytes`, `_table_with_header`, `_docs`, `_doc_refs`, `counted_findings` | Small helpers (load the template, find a table by its header text, list documents, count findings by severity). |
| `build_report(st, mode, template_path)` | Fills the template in place: global substitutions (application name, date, reference) then `_doc_control`, `_executive`, `_application`, `_processes`, `_architecture`, `_controls`, `_testing`, `_findings`, `_qa_appendix_signoff`; draft banner; table of contents synced; Word asked to refresh fields. Returns `(docx_bytes, issues)`. |
| `_doc_control` … `_qa_appendix_signoff` | One function per report section. Each locates its region by **heading or table-header text** (not page numbers), clears the template's sample rows, and writes the real data. `_findings` clones the per-finding detail table, sets severity colours and the New/Existing and treatment-timeline cells. |
| `_fill_detail_table(tb, f, c, residual_ref)` | Fills one finding's detail table. |

### 7.15 `pt/pipeline.py` - the PT logic

| Function | What it does |
|---|---|
| `SCOPE_FIELDS`, `CONTEXT_FIELDS` | The nine scope fields with extraction rules; extra context fields. |
| `load_catalogue()`, `retrieve_catalogue(name, cat)` | Reads `catalogue/pt_catalogue.json` (seeded from `PT_CATALOGUE_SEED`); finds exact/similar guidance. Guidance is **never evidence**. |
| `build_candidates(state)` | See 6. |
| `add_manual_candidate(...)` | Tester-typed finding stored as a tester-origin fact. |
| `_norm_choice(v, allowed)` | Maps text like "high" to the allowed value. |
| `confirm_candidate`, `reject_candidate` | See 6. |
| `propose_history_pt(f, state)` | Proposes New/Existing from previous-report facts. |
| `answer_scope(state, blocks)` | LLM 2 scope extraction; checks that the end date is not before the start date; tools only if cited. |
| `draft_finding(state, finding, blocks)` | LLM 2 drafting for one confirmed finding (prompt `DRAFT_SYSTEM`). |
| `merge_ratings(finding, proposals)` | Tester/analyst ratings are kept; missing ones become `llm2_proposal` (status `proposed`) or `pending`. |
| `rating_consistency(finding)` | Warns when severity differs by two or more levels from the impact/likelihood average (never auto-changes). |
| `report_findings(state)` | Confirmed, non-removed findings in report order, numbered. |
| `summary(state)` | Section 1.3: counts per severity, the summary paragraph, and table rows. |

### 7.16 `pt/export.py` - the PT Word report

| Function | What it does |
|---|---|
| `export_gates(st)` | **Block**: no confirmed findings and test not completed, undecided candidates, unapproved/stale findings, pending ratings, screenshots without captions, unconfirmed scope fields, no confirmed tools, no report date/reference/document history. **Warn**: rating inconsistencies, possible duplicates, unlinked images, missing sign-off names, the known template inconsistencies. |
| `build_report(st, mode, template_path)` | Fills the template: cover and reference, `_history`, `_introduction`, `_scope_table`, `_summary` (count table, chart, 7-column table), `_details` (one table per finding, with evidence images), `_tools`, `_signoffs`. In *reviewed* mode only approved findings are printed. Afterwards it **scans every part of the document for leftover sample text** (e.g. the original OFSAA example) and reports it. |
| `_fmt_date`, `_iso`, `_set_date_sdt`, `_duration` | Date handling for content controls and the duration cell. |
| `_show`, `_rating_text`, `_scope`, `_scope_val`, `_evidence_assets`, `_tables`, `_table_after`, `_summary_for` | Small helpers (display values, locate tables, derive summary for printed findings). |
| `_fill_finding_table(tb, f, c)` | Fills one finding's table (description, impact, OWASP, ratings, recommendation, evidence images). |

### 7.17 `docx_engine.py` - Word XML helpers

Low-level helpers that edit the template **in place**, preserving headers, footers, logos, styles, numbering,
content controls, charts. Grouped:

| Group | Functions |
|---|---|
| Load/save | `load(data)`, `save(doc)`, `prune_orphan_media(doc)` (drops images no longer referenced) |
| Navigation | `body`, `text_of`, `nearest_p`, `own_texts`, `para_text`, `style_of`, `siblings_between`, `find_heading`, `next_heading`, `next_table`, `find_paragraph`, `is_pagebreak` |
| Cloning/editing | `strip_ids`, `clone`, `insert_after`, `remove`, `replace_in_paragraph`, `xml_parts`, `replace_everywhere` (body, text boxes, headers, footers), `make_run`, `set_para_text`, `new_para_like`, `insert_paras_after` |
| Tables and content controls | `rows`, `cells`, `cell_text`, `set_sdt_text` (dropdown/date/text controls), `set_checkbox`, `checkboxes`, `set_cell`, `set_fill`, `severity_cell` (colour-coded; unknown severity gets a neutral fill), `fill_rows` (clone a template row per data row) |
| Pictures and charts | `picture_paragraph`, `update_first_chart` (updates the cached chart data **and** its embedded workbook) |
| Lists/TOC | `restart_list_for` (restart numbering), `sync_toc` (keeps the cached table of contents consistent with the generated headings), `request_field_update` (Word refreshes fields on open) |

### 7.18 `tools.py` - CR Summarizer and BRD Gap Detector

Logic is the old portal's: same prompts (`CR_SYSTEM_PROMPT`, `GAP_SYSTEM_PROMPT`), same layout, one LLM call each.

| Function | What it does |
|---|---|
| `ToolError` | User-facing error (becomes HTTP 400). |
| `parse_doc_to_text(filename, data)` | PDF (pdfplumber) or DOCX → plain text. |
| `parse_spreadsheet_to_text(filename, data)` | Excel/CSV → the same per-sheet text dump as the old portal. |
| `_check_size(data)` | Enforces `max_upload_mb`. |
| `cr_summary(filename, data)` | Parses the CR and asks for the three-section Markdown summary. |
| `cr_summary_saved` / `gap_analysis_saved` | Run `cr_summary` / `gap_analysis` unchanged, then `_save` the result to `cr_summaries/<CR…>.json` or `gap_analyses/<GA…>.json` (file names and sizes, user, time, result text; never the uploaded files). A storage failure is reported with the result and does not lose it. |
| `list_saved` / `get_saved` / `delete_saved(kind, …)` | Saved results per tool (`SAVED`: `cr`, `gap`), newest first. Visible to everyone when `open_access` is on, otherwise to the author and `ADMIN_USERS`. Ids must match the tool's prefix + 10 hex characters. |
| `gap_analysis(brd_name, brd_data, q_name, q_data)` | Parses BRD + questionnaire, asks for the contradictions table. |
| `start(actor, fn, *args)`, `status(actor, jid)` | Run in a background thread; results kept in memory for one hour, **visible only to the requesting user**, never written to storage. |

### 7.19 `compat.py`

`pymupdf()`, `python_docx()`, `environment_report()`: resolve libraries when the code env contains look-alike packages
(`fitz==0.0.1.dev2`, `docx==0.2.4`) and report versions for `/api/environment`. The parsers no longer depend on it.

---

## 8. Webapp backend (`backend.py`) - every HTTP route

Helpers: `actor()` (current user), `is_admin(user)` (everyone when `open_access`), error handlers
(`ServiceError`/`ToolError` → JSON error with the right code; any other exception → "Internal error - see the webapp
backend log" and the stack goes to the log, never request content), `body()` (JSON body), `ok(st, **extra)`
(returns `{ok, state, job}`).

| Route | Method | Does |
|---|---|---|
| `/api/me` | GET | User, admin flag, `open_access`, configured LLM id |
| `/api/environment`, `/api/modules`, `/api/llm/test` | GET | Diagnostics: library versions, import self-check of every module, LLM connection test |
| `/api/meta` | GET | Reference data for the UI (roles, fields, controls, scales, scope fields) |
| `/api/assessments` | GET / POST | List / create |
| `/api/assessments/<aid>` | GET | State + running job |
| `…/access` | POST | Set members |
| `…/documents` | POST | Upload one or many files (multipart: `files[]` with matching `roles[]`); per-file result |
| `…/documents/<id>/role`, `/remove`, `/original`, `/blocks` | POST/GET | Change role, remove, download original, list blocks |
| `…/assets/<id>` | GET / POST | Image / set purpose, finding, caption |
| `…/evidence` | POST | Resolve fact/block ids for the evidence panel |
| `…/jobs` | POST | Start a stage (`full`, `extract`, `answer`, `rules`, `assess`, `reassess`, `prepare`, `candidates`, `scope`, `draft`, `draft_all`) |
| `/api/jobs/<jid>` | GET | Job status (progress text, error) |
| `…/metadata` | POST | Report metadata |
| `…/audit` | GET | Audit trail |
| `…/gates` | GET | Export issues (block/warn) |
| `…/export` | POST | Build a `draft` or `reviewed` report |
| `…/reports/<rid>` | GET | Download a stored report |
| `…/isra/answers/<qid>` (+`/revert`) | POST | Edit / revert an answer |
| `…/isra/controls/<cid>` | POST | Control decision |
| `…/isra/findings`, `/<fid>`, `/<fid>/review` | POST | Add / edit / review ISRA finding |
| `…/isra/residuals`, `/<rid>/delete` | POST | Residual risks |
| `…/pt/candidates`, `/<cid>/confirm`, `/<cid>/reject` | POST | Manual candidate; confirm; reject |
| `…/pt/scope/<field>` | POST | Edit scope field |
| `…/pt/findings/<fid>`, `/review`, `/remove`, `/propose-catalogue` | POST | Edit, approve, remove/restore, propose guidance |
| `…/pt/order`, `…/pt/tools` | POST | Report order; confirmed tools |
| `/api/catalogue`, `/api/catalogue/proposals/<pid>/approve` | GET/POST | Catalogue (admin only for approval) |
| `/api/templates`, `/api/templates/<kind>` | GET / POST | Template status / upload |
| `/api/tools/cr`, `/api/tools/gap`, `/api/tools/jobs/<jid>` | POST/GET | CR summary / BRD gap; poll result |
| `/api/tools/<cr|gap>/saved`, `/api/tools/<cr|gap>/saved/<id>` | GET / GET, DELETE | Saved CR summaries and gap analyses: list, open, delete |

---

## 9. Webapp frontend

### 9.1 `body.html`
The page skeleton: top bar with the brand, the main navigation (`Assessments`, `CR Summarizer`, `BRD Gap Detector`, and
a hidden `Diagnostics` button), the `#view` area, the evidence side panel, the modal dialog and the toast.

### 9.2 `style.css`
Teal/navy theme. Notable classes: `.card`, `.tabs`, `.badge` (+ `.ok/.warn/.bad/.info`), `.sev-*` severity colours,
`.jobbar` (running job), `table.data`, `table.steps` (Processing), `table.mini` (structured answers), `.modal`,
`.side-panel` (evidence), `.toast`.

### 9.3 `app.js` - vanilla JavaScript, no libraries
All data from documents or the model is inserted **as text** (never `innerHTML`) to prevent script injection.

| Section | Functions |
|---|---|
| **Backend discovery** | `backendFn` (find Dataiku's URL helper lazily), `validPrefix` (reject unfilled `${backendUrlPrefix}`), `backend(path)`, `candidatePrefixes`, `discoverBackend` (probes `/api/me` on candidate prefixes), `waitForBackendHelper`, `boot` |
| **DOM and formatting** | `h(tag, attrs, ...children)` (element builder), `add`, `$`, `clear`, `fmt`, `fmtItem`, `renderValue` (lists of records → table), `when`, `sevBadge`, `badge`, `toast` |
| **API** | `api(method, path, body)` (turns an HTML error page into a clear message), `download`, `A(path)` (prefix with the open assessment), `post(path, body, msg)` (POST then apply the returned state) |
| **Modal** | `openModal`, `closeModal`, `modalSubmit`, `field`, `select`, `confirmAction` (plain confirm dialog; there is no reason box anywhere) |
| **Views** | `S` (global state), `setView`, `render`, `renderList` (assessment list + create), `openAssessment`, `refresh`, `applyState`, `renderAssessment` (header + tabs + the bottom *Back / Skip this section / Next* bar; skipped tabs are shown greyed, in the browser only), `goTab`, `tabCount`, `editAccess` |
| **Evidence panel** | `evBtn` (the "i" button), `openPanel`, `closePanel`, `showEvidence` |
| **Documents tab** | `tabDocuments` (multi-file upload with a role per file, role change, remove, view parsed blocks), `roleLabel`, `showBlocks` |
| **Processing tab** | `ISRA_STAGES`, `PT_STAGES`, `stageName`, `stageSummary` (plain-language result), `tabPipeline` (steps table), `factTable`, `startJob`, `pollJob` |
| **ISRA tabs** | `tabApplication` (criticality card + valuation table + application fields), `answerRow`, `editAnswer`, `ans`, `ansStatus`, `tabAnswers` (Questions), `tabControls`, `sectionTitle`, `decideControl`, `tabFindings`, `reviewFinding`, `editFinding`, `tabResidual`, `editResidual` |
| **PT tabs** | `tabCandidates`, `confirmCandidate`, `tabScope`, `editScope`, `ratingCell`, `tabPtFindings`, `move`, `editPtFinding`, `tabImages` |
| **Report tabs** | `tabDetails` (report date, reference, history, sign-offs, QA), `rowsEditor`, `tabExport` + `doExport` (gates, draft/reviewed export, download), `tabAudit` |
| **Tools** | `runTool`, `renderCR`, `renderGap`; `toolReport` lays the answer out as a report (title block with source file and time, one panel per numbered section, severity badges in tables, *Copy text* and *Print / Save as PDF*); `printReport` prints the report from an isolated blank frame with its own `REPORT_PRINT_CSS`, so the host page's print rules (Dataiku's Bootstrap strips all colours when printing) cannot change it, and the PDF looks like the screen; `loadSaved(kind, …)` with `SAVED_TOOLS` lists the saved results of either tool (open, delete, filter); `mdNormalize`, `inline`, `markdown` (safe Markdown renderer, text nodes only, tolerant of ```markdown fences, headings without a space, `**1. Title**` lines, nested lists) |
| **Diagnostics** | `renderAdmin` (templates, LLM test, library self-check, environment), `approveProposal` - reachable only by adding `#admin` to the URL |

ISRA tabs: Documents · Processing · Application & Valuation · Questions · Controls · Findings · Residual risks ·
Report details · Export · Audit trail. PT tabs: Documents · Processing · Finding candidates · Scope & tools ·
Confirmed findings · Screenshots · Report details · Export · Audit trail.

---

## 10. Business rules reference

### 10.1 Application valuation (Appendix 2) → criticality

| Parameter | Values (rating) |
|---|---|
| Application access | Internal 1 · Internet Facing 4 |
| Financial | Non-Financial 1 · Financial 3 |
| Users | internal ≤100 → 1, ≤500 → 2, more → 3 (above 5000 is provisional); external ≤100 → 1, ≤1000 → 2 (exactly 1000 is provisional), more → 3. Mixed populations use the higher rating. |
| Confidentiality | Public 1 · Internal Use 2 · Confidential 3 · Strictly Confidential 4 |
| Integrity | Low 1 · High 2 |
| BIA availability | Normal 1 · Critical 2 · Mission Critical 4 |
| Transactional | Non-Transactional 1 · Transactional 4 |
| PCI | Non-PCI 1 · PCI 3 |

Asset value = sum (max 27). Bands: **Low 1-11 · Medium 12-16 · High 17-22 · Crown Jewel 23-27**.
**Crown Jewel overrides** (any one triggers Crown Jewel): Transactional; Internet Facing; designated Critical
Infrastructure. If an input is unknown the value is a *range*; if the range spans bands or an override is unknown, the
criticality stays `pending` (and the reviewed export is blocked).

### 10.2 Severity (Appendix 3)

`severity(impact, likelihood)` on the ordered pair: (5,5) Very High; (5,4),(4,5),(4,4) High; (5,3),(5,2),(4,3),(3,5),
(3,4),(3,3),(2,5) Medium; (5,1),(4,2),(3,2),(2,4),(2,3),(2,2),(1,5) Low; the rest Very Low. The full table is
`SEVERITY_MATRIX` in `config.py`. **Severity is calculated, never typed in.** Remediation timelines: Critical =
immediate, High = 1 month, Medium = 3 months, Low = 6 months. In per-finding detail tables "Very High" prints as
"Critical" (a template quirk, kept and flagged).

### 10.3 The 25 controls (what the rules check)

| Id | Control | Applies when | Compliant when |
|---|---|---|---|
| AC01 | BSF user ID used to sign in | Internal app | Yes |
| AC02 | MFA for e-banking | Customer-facing, or internet-facing and PCI | Reported yes → needs analyst confirmation of factors |
| AC03 | Password expiry (60 days regular, 30 admin) | Not AD-integrated (No/Hybrid) | Enforced and within limits |
| AC04 | Disable new user after 14 days idle | Not AD-integrated | Configured ≤ 14 days |
| AC05 | Disable inactive account after 90 days | Not AD-integrated | Configured ≤ 90 days |
| AC06, AC07 | Profiles / roles documented | Always | Yes |
| AC08 | Number of roles | Always (informational) | n/a |
| AC09 | Maker/Checker | Always | Yes; "No" is routed to LLM 3 |
| CR01, CR02 | Encryption in transit / at rest | Confidential or Strictly Confidential data | Protected, no weak algorithm, evidence of algorithm/key length |
| CR03 | Password storage encrypted | Stores passwords | Adaptive hashing (bcrypt/scrypt/argon2/pbkdf2); else routed |
| CR04 | OTP storage encrypted | Stores OTP | Protected |
| CR05 | Card data encrypted | Stores card data | Protected |
| INF01 | 3-tier architecture | Crown Jewel or Internet Facing | Yes |
| INF02 | No insecure protocols | Always | "No insecure protocol" |
| INF03 | WAF deployed | Customer-facing | Yes |
| INF04 | Shared folders | Always | No shared folders; "Yes" is routed to LLM 3 |
| INF05 | Hosted in PCI segment | PCI | Yes |
| SC01 | Source code certified by CISD | Always | Yes; COTS is routed to LLM 3 |
| LM01 | SIEM integration | Crown Jewel or Internet Facing | Yes |
| LM02 | Database monitoring | Crown Jewel | Yes |
| PD01, PD03 | Training; more than one support resource | Always | Yes |
| PD02 | Technical accounts and rights | Always | Always routed to LLM 3 (least privilege) |

Each rule carries a basis: **D** = documented in the CISD template; **P** = provisional engineering interpretation
(configurable, awaiting CISD confirmation). A control that is not applicable is `NA`. `route` says who must decide a
`pending` control: `llm3` (model proposes, analyst confirms) or `analyst`.

### 10.4 Export gates

*Block* issues refuse a **reviewed** export; a **draft** is always possible and shows "Pending review" in place of
unknown values and a red "DRAFT" banner. Lists are in 7.14 (ISRA) and 7.16 (PT). Template quirks that are kept and
reported: the PT introduction refers to "section 3" while the methodology is Section 7; "Critical" vs "Very High".

---

## 11. LLM usage: tasks, prompts, validation and retries

| Task name | File | Purpose | Output checked by |
|---|---|---|---|
| `LLM1_FACTS_ISRA` / `_PT` | `facts.py` | Convert blocks into atomic facts with citations | attribute present; block ids exist; uncited facts retried then dropped |
| `LLM2_ISRA_ANSWERS_<GROUP>` | `isra/answers.py` | Answer questions from facts | every question answered (last attempt: unknown); evidence required for `answered` |
| `LLM2_PT_SCOPE` | `pt/pipeline.py` | Fill the nine scope fields and list tools | all fields present; `supported` needs facts; tools need facts |
| `LLM2_PT_FINDING` | `pt/pipeline.py` | Draft one confirmed finding; propose missing ratings only | required text; OWASP code valid; ratings in the allowed lists |
| `LLM3_ISRA_RISK` | `isra/risk.py` | Verdicts for routed controls; draft risks with impact and likelihood | decisions only for routed controls; real basis ids; ratings 1-5 or null |
| `CR_SUMMARY`, `BRD_GAP` | `tools.py` | Old-portal prompts, unchanged | none (free text) |
| `OCR_IMAGE` | `ocr.py` (multimodal model) | Transcribe one image or scanned page | non-empty reply; `NO_TEXT` = no text; failures recorded per image, never fatal |
| `OCR_SELFTEST` | `ocr.py` (multimodal model) | Diagnostics: read a generated test image | the reply must contain the test code |

**Safeguards**

- All prompts include `UNTRUSTED_NOTICE`; model reasoning (`<think>…</think>`) is stripped and never stored.
- Citations are **resolved by the backend** (`evidence_view`, `_envelope`); model-invented fact/block ids are dropped.
- `complete_json` retries twice, feeding back the validation error; cut-off replies get a "be shorter" hint.
- A stray backslash in the model's JSON (`C:\Program Files`, `\_`) is repaired in `extract_json` (kept as a literal
  backslash) instead of costing a full retry; any other malformed JSON is still retried.
- On the last attempt, validators *repair safely* instead of failing the stage: missing answers → `unknown`; uncited
  facts and baseless risks are dropped; out-of-range ratings → null. Nothing is invented to fill the gap.
- Request content is never logged; only task names, attempt counts and short error reasons.

---

## 12. Configuration reference (`SETTINGS` in `config.py`)

| Key | Default | Meaning |
|---|---|---|
| `llm_id` | `GENERATION_LLM_ID` = `openai:Nutamix_GPU:qwen3-32b` | Text model used by every stage (`openai:<connection>:<model>`). Override with project variable `cisd_llm_id` or env `CISD_LLM_ID`. |
| `multimodal_llm_id` | `MULTIMODAL_LLM_ID` = `openai:qwen3-6-35b-a3b-fp8:qwen36-35b-a3b-fp8-1` | Vision model used for OCR (transcription only). Override with `cisd_multimodal_llm_id` / `CISD_MULTIMODAL_LLM_ID`. |
| `managed_folder` | `cisd_workbench` | Managed folder (name or id) for all data. |
| `open_access` | `True` | **Test phase**: every signed-in user sees and edits everything and counts as admin. Set `False` for production. |
| `isra_template_path`, `pt_template_path` | `templates/TEMPLATE_*.docx` | Where the approved templates are expected (a top-level file with a matching name is also found). |
| `max_upload_mb` | 40 | Per-file upload limit. |
| `llm_max_retries` | 2 | Retries per LLM call (3 attempts in total). |
| `llm3_batch_size` | 5 | Basis items per risk-assessment call. |
| `llm_temperature` | `None` | `None` = do not override (same call as the old portal). |
| `extraction_chunk_chars` | 9000 | Max characters of source text per extraction call. |
| `ocr_enabled` | `True` | Master switch for OCR (assessments and the CR/BRD tools). |
| `ocr_scanned_pdf_pages`, `ocr_embedded_images` | `True`, `True` | Read scanned PDF pages / read uploaded images and images inside documents. |
| `ocr_page_dpi` | 150 | Rendering resolution of scanned pages. |
| `ocr_max_side_px`, `ocr_min_side_px` | 2000, 60 | Larger images are scaled down; smaller ones (icons) are skipped. |
| `ocr_max_items_per_run` | 200 | Model calls per OCR run; the rest stays pending for the next run. |
| `ocr_block_chars` | 1500 | Size of OCR prose passages. |

Other module-level knobs: `service.ADMIN_USERS` (logins that see everything when `open_access` is off).

---

## 13. Local development, tests, tools, environment

**Run locally (no Dataiku, mock LLM):** `python local_dev/run_local.py --port 8100` then open `http://127.0.0.1:8100`.
It needs `local_dev/TEMPLATE_ISRA.docx` and `TEMPLATE_PT.docx` (not in the repo). `--real-llm` uses a real model.

`mock_llm.py` answers from the prompt text only (turns `KEY: value` lines into facts, copies facts into answers,
drafts one risk per Non-Compliant control), so it **cannot hallucinate** and is ideal for checking the safety rules.

| Test | Run | Checks |
|---|---|---|
| `tests/e2e_local.py [outdir]` | `python tests/e2e_local.py` | 36 checks through the real Flask routes: multi-file upload, duplicate rejection, access modes, ISRA full pipeline, gates, draft/reviewed export, optional reasons, PT (no findings from questionnaires, confirmation, ratings, exports), CR/BRD tools. Needs the templates. |
| `tests/test_pt_export_modes.py` | `CISD_LOCAL_STORE=$(mktemp -d) python tests/test_pt_export_modes.py` | PT export: reviewed, zero-findings completed/not completed, reviewed filter. |
| `tests/test_llm_resilience.py` | `python tests/test_llm_resilience.py` | Cut-off JSON, AC02-style decisions, uncited facts, missing answers, batching. |
| `tests/test_ocr.py` | `python tests/test_ocr.py` | OCR step with a stub vision model: uploaded images, scanned pages, images in PDF/Word, duplicates, roles (no PT candidate from a scope scan), OCR flags, failures/circuit breaker/cap, re-runs, unique block ids, CR/BRD scanned PDFs, diagnostics. No templates needed. |
| `tests/test_saved_results.py` | `python tests/test_saved_results.py` | Saved CR summaries and gap analyses: stored per run (result only), newest first, open, delete, kept separate per tool, access with `open_access` off, malformed/cross-tool ids, a save failure still returns the result. |
| `tests/test_ops_messages.py` | `python tests/test_ops_messages.py` | Missing managed folder → clear message; job start/outcome/reason in the backend log; image-only documents with no OCR text explain why. |
| `tests/test_install_library.py` | `python tests/test_install_library.py` | The installer with stand-ins for the Dataiku library, folder and webapp. Covered: fresh install; repairing `isra/export.py`; an inconsistent ZIP refused before writing; unsafe paths; dry run; second run with no change; backups; ambiguous webapps; a failed write and its re-run. |
| `tests/test_env_compat.py` | in the code env | Library resolution and versions. |

`tools/make_manifest.py` - run it **before every commit that touches `dataiku/project_lib`** (it updates the
fingerprints inside `tools/verify_library.py`). `tools/verify_library.py` - paste into a Dataiku notebook and call
`verify()` to list which library files on the server are `OUTDATED`, `MISSING` or `EXTRA`.

**Code environment:** Python 3.11. Needed: `Flask`, `python-docx==1.2.0`, `openpyxl==3.1.5`, `PyMuPDF`, `pdfplumber`
(CR/BRD PDFs), `pandas`, `numpy==1.26.4`, `Pillow`. `env/dataiku_p311_requirements.txt` is the frozen P311 list.

---

## 14. Deploying on Dataiku, and a troubleshooting map

**Deploy**
1. Create the code env (Python 3.11) with the packages above; select it on the webapp.
2. Create the managed folder `cisd_workbench`; upload the two approved Word templates into it.
3. Create a Standard webapp with a Python backend.
   The first time, paste `backend.py` into its Python tab, so that the installer can recognise it.
4. Upload the repository ZIP (GitHub → Code → Download ZIP) into `cisd_workbench`.
   Then run `tools/install_library.py` in a project notebook. It writes `python/cisd`, fills the four webapp tabs
   and restarts the backend.
5. For every later update, upload the new ZIP and run the installer cell again. It writes only what changed, keeps
   backups under `_install_backups/`, and never deletes.

**By hand** (only if the installer cannot be used):
- Copy `dataiku/project_lib/python/cisd` into **Libraries** → `python/cisd/`, keeping `isra/` and `pt/` with their
  `__init__.py`.
- Paste the four webapp files into their tabs.
- Restart the backend after **every** library change, because the library is imported once at start-up.
- Check the result with `verify()` from `tools/verify_library.py`.

`install_library.check_library(files)` is the pre-install check. It parses every module and resolves every
`cisd` import, relative or absolute, to a module and a top-level name.

If the webapp's settings do not expose the four tabs under the keys `python` / `html` / `css` / `js`, the installer
leaves the tabs alone and says so. It still installs the library and restarts the backend.

**Troubleshooting map**

| Symptom | Cause | Fix / where |
|---|---|---|
| `Managed folder name not found: cisd_workbench in <PROJECT>` (or the UI says the managed folder does not exist) | The project (e.g. a new copy such as `CISD_3`) has no folder named `cisd_workbench` | Create the managed folder with that name in the project and upload the two templates into it, or set `SETTINGS["managed_folder"]` |
| A job ends after a few seconds | The step failed early or had nothing to do | The backend log has `Job … FAILED: stage '…': <reason>` and a stack, or `finished` plus one `step '…' done in N s` line per step and the OCR counts |
| "Nothing readable yet: the documents contain only images or scanned pages…" | OCR read no text (no text, or the vision model failed) | Processing tab → *Read images (OCR)* result; Diagnostics → *Test LLM connection* (vision model) |
| "Backend not reachable … `${backendUrlPrefix}`" | Dataiku's URL helper returned an unfilled placeholder | `app.js` `discoverBackend` probes other prefixes; restart backend; check the Logs tab |
| `ImportError: cannot import name 'x' from 'cisd.compat'` / `module 'cisd.docx_engine' has no attribute 'load'` | The library on Dataiku has **old files** | Run the installer with the current ZIP (or `verify()` and replace every `OUTDATED/MISSING` file); restart the backend |
| `No module named 'cisd.isra.pipeline'` (from `isra/export.py`, line 17) | `isra/export.py` on Dataiku holds the content of `pt/export.py` (copy-paste mix-up); only the PT file imports `.pipeline` | Run the installer with the current ZIP: it rewrites `isra/export.py` (backup kept) and restarts the backend |
| Installer: `NOT INSTALLED: The ZIP's library is not consistent…` | The ZIP is not a clean download of the repository | Download the ZIP again from GitHub; nothing was changed on Dataiku |
| Installer: `No webapp in this project runs the CISD backend yet` | No webapp's Python tab imports `cisd` | Paste `backend.py` into the webapp's Python tab once, or set `WEBAPP_ID` |
| `LLM Mesh returned an unsuccessful response: …` | Wrong `llm_id` (e.g. connection name) or no access | `/api/llm/test` (open the webapp with `#admin`); fix `llm_id` or project variable `cisd_llm_id` |
| `LLM task … attempt N failed: …` in the log | The model broke a rule; the call is retried (normal) | Only a problem if all 3 attempts fail → the stage shows `failed`; re-run just that step |
| `No file at …/templates/TEMPLATE_ISRA.docx` / "approved template has not been uploaded" | Template missing from the managed folder | Upload it (any location from 7.3 `find_template`) |
| Export button says blocked | Reviewed export gates | Open Export tab → read the issues; draft export is always possible |
| Job seems stuck / "A processing job is running" | Edits are locked while a job runs | Wait; if the backend restarted, start the step again |
| PDF upload says "Missing PDF dependency" (CR/BRD) | `pdfplumber` not installed | Add to the code env |

---

## 15. Cookbook: where to change what

| I want to… | Change |
|---|---|
| Use another LLM | `SETTINGS["llm_id"]` or project variable `cisd_llm_id` |
| Require a reason again | `edits._need_reason` - raise `ServiceError` when empty |
| Switch to production access control | `SETTINGS["open_access"] = False`, fill `service.ADMIN_USERS` |
| Change a valuation rating or band | `config.VALUATION_RULES`, `CRITICALITY_BANDS` (and bump `RULESET_VERSION`) |
| Change a control rule | `isra/rules.py` `evaluate_control` (one block per control id) |
| Add a control or question | `isra/catalogue.py` (+ rule in `rules.py`, section titles in the exporter, answer shape in `answers.py`) |
| Change the severity matrix or labels | `config.SEVERITY_MATRIX`, `IMPACT_LABELS`, `LIKELIHOOD_LABELS` |
| Change risk-drafting behaviour | `isra/risk.py` `SYSTEM` prompt, `llm3_batch_size` |
| Change PT scope fields | `pt/pipeline.py` `SCOPE_FIELDS` (+ `pt/export.py` `_scope_table`) |
| Change what a PT approval requires | `edits.pt_review_finding` |
| Change report layout | The Word **template** first; code only fills it. Section functions in `isra/export.py` / `pt/export.py` find their place by heading/table text |
| Change OCR behaviour | `ocr.py` (`OCR_SYSTEM` prompt, `to_blocks` passage splitting) and the `ocr_*` settings; turn it off with `ocr_enabled` |
| Speed up processing | Run independent LLM calls in parallel (e.g. the 5 answer groups, risk batches) - currently sequential |
| Add a diagnostic route | `backend.py` (diagnostics are under `/api/...`) |

---

## 16. Known limits and open items

- **Not verified against every real Dataiku API**: managed-folder calls and `get_auth_info_from_browser_headers` follow
  the documented behaviour but have only been exercised on the user's instance for the paths used so far.
- **Provisional rules (basis P)** - the impact/likelihood rubric, several control applicabilities and the PT severity
  criteria need CISD sign-off.
- **OCR quality depends on the vision model**: handwriting, low-resolution scans and dense diagrams can be misread.
  OCR text is always marked, and diagram arrows/layout are not captured (only the text labels).
- **Jobs run in memory** - restarting the backend forgets running jobs (saved results are safe).
- **LLM calls are sequential** - a full ISRA run takes minutes.
- **Template quirks kept and flagged** (PT "section 3" vs 7; "Critical" vs "Very High").
- **Catalogue proposals** have no UI button at the moment (routes exist).
- Evidence fields are still required where a record would otherwise have no basis: the evidence note of a manually added
  ISRA finding, and the mitigation and verification evidence of a residual risk. These are evidence, not change reasons.
- *Skip this section* only moves to the next tab; it does not mark anything done. The Export tab's gates still list what is missing.

---

## 17. Glossary

| Term | Meaning |
|---|---|
| ISRA | Information Security Risk Assessment report |
| PT / Grey Box | Penetration test with partial knowledge of the application |
| CISD | Corporate Information Security Division (the reviewing team) |
| BSF | The bank (Banque Saudi Fransi) |
| Block | A cited piece of a document (a cell, paragraph or page) with an id like `B0007` |
| Fact | An atomic claim extracted from blocks, with evidence |
| Evidence-first | Answers come from facts; no facts means `unknown` |
| Crown Jewel | The highest criticality class |
| Basis D / P / E / I | Documented / Provisional / Evidence / Implementation mechanism |
| Routed control | A control the rules cannot decide alone; sent to LLM 3 or an analyst |
| Stale | A finding whose basis (controls/ratings) changed after it was drafted; must be reassessed |
| Stub | A placeholder finding for a Non-Compliant control the model did not cover |
| Gate | A pre-export check; *block* refuses a reviewed export, *warn* is informational |
| Draft / Reviewed | Export modes: draft shows "Pending review" and a banner; reviewed requires every gate to pass |
| Snapshot | A frozen copy of the assessment used to build one report |
| Content control | A Word dropdown/date/checkbox field in the template |
| LLM Mesh | Dataiku's governed gateway to approved language models |
