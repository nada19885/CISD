"""
Versioned configuration for the CISD assessment workbench.

Every rule carries a ``basis`` label taken from the implementation blueprints:

    D  - Documented: stated in the supplied CISD template (primary business rule)
    P  - Provisional: engineering interpretation / external-standard inspired,
         configurable and pending CISD confirmation
    E  - Evidence: must come from documents, testers or authorized people
    I  - Implementation mechanism

Change the values here (and bump RULESET_VERSION) instead of editing pipeline code.
"""

RULESET_VERSION = "ISRA-PT-RULES-0.1"

# ---------------------------------------------------------------------------
# Platform settings (edit for your Dataiku instance)
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# LLM & VLM model registration (Dataiku LLM Mesh ids: openai:<connection name>:<model id>)
# ---------------------------------------------------------------------------
# Text generation: every current stage (fact extraction, question answering, risk assessment, PT drafting,
# CR summary, BRD gap) uses this model.
GENERATION_LLM_ID = "openai:Nutamix_GPU:qwen3-32b"
# Multimodal (vision) model: OCR of uploaded images, scanned PDF pages and images embedded in PDF/Word/Excel
# files (see ocr.py). It only transcribes; everything else is done by the generation model.
MULTIMODAL_LLM_ID = "openai:qwen3-6-35b-a3b-fp8:qwen36-35b-a3b-fp8-1"

SETTINGS = {
    # Both can be overridden without code changes by Dataiku project variables "cisd_llm_id" /
    # "cisd_multimodal_llm_id" (Project > Variables, "standard" JSON) or the env vars CISD_LLM_ID /
    # CISD_MULTIMODAL_LLM_ID.
    "llm_id": GENERATION_LLM_ID,
    "multimodal_llm_id": MULTIMODAL_LLM_ID,
    # Managed folder (id or name) used for originals, state, templates and exports.
    "managed_folder": "cisd_workbench",
    # TEST PHASE: every signed-in user can open and edit every assessment and is treated as an administrator.
    # Set to False for production: access is then limited to the owner, listed members and ADMIN_USERS.
    "open_access": True,
    # Paths of the approved Word templates inside the managed folder.
    "isra_template_path": "templates/TEMPLATE_ISRA.docx",
    "pt_template_path": "templates/TEMPLATE_PT.docx",
    "max_upload_mb": 40,
    "llm_max_retries": 2,
    # Risk assessment (LLM 3): basis items per model call (smaller = shorter answers, less chance of a cut-off reply).
    "llm3_batch_size": 5,
    # None = do not override (identical to the previous portal's query_dataiku_llm call). Set e.g. 0.0 to force it.
    "llm_temperature": None,
    # Max characters of source text sent in one extraction call.
    "extraction_chunk_chars": 9000,
    # OCR with the multimodal model (the "Read images (OCR)" step, run before fact extraction).
    "ocr_enabled": True,
    "ocr_scanned_pdf_pages": True,       # PDF pages without a text layer are rendered and read
    "ocr_embedded_images": True,         # images inside PDF/Word/Excel files, and uploaded image files
    "ocr_page_dpi": 150,                 # rendering resolution of scanned PDF pages
    "ocr_max_side_px": 2000,             # larger images are scaled down before they are sent
    "ocr_min_side_px": 60,               # smaller images (icons, bullets) are skipped
    "ocr_max_items_per_run": 200,        # bound on model calls per run; the rest stays pending for the next run
    "ocr_block_chars": 1500,             # OCR text is split into passages of about this size
}

PLACEHOLDER_VALUES = {
    "select", "to be filled", "to be filled if \"other\" was selected",
    "choose an item.", "choose an item", "choose one", "<application name>",
    "n/a - not filled", "tbd", "please select", "to be filled if \"multiple business group\" was selected",
}

ALLOWED_EXTENSIONS = {".xlsx", ".xlsm", ".csv", ".pdf", ".docx", ".png", ".jpg", ".jpeg", ".gif", ".bmp"}

# ---------------------------------------------------------------------------
# Document roles
# ---------------------------------------------------------------------------
ISRA_DOC_ROLES = {
    "business_questionnaire": "Business questionnaire",
    "technical_questionnaire": "Technical questionnaire",
    "brd": "BRD / functional specification",
    "meeting_minutes": "Meeting minutes (MOM)",
    "application_diagram": "Application architecture diagram",
    "network_diagram": "Network architecture diagram",
    "source_code_certificate": "Source code review / certificate",
    "va_report": "VA & configuration scan report",
    "pt_report": "Penetration testing report",
    "historical_findings": "Previous ISRA / historical findings",
    "mitigation_evidence": "Mitigation / remediation evidence",
    "other": "Other evidence",
}

PT_DOC_ROLES = {
    "testing_results": "Testing results / finding list (tester)",
    "tester_notes": "Tester notes / observations",
    "scope": "Scope / application documentation",
    "previous_report": "Previous PT report (history)",
    "policy": "Policy / standard",
    "screenshot": "Screenshot / evidence image",
    "other": "Other",
}

# Only facts coming from these roles may ever become PT finding candidates.
PT_FINDING_SOURCE_ROLES = {"testing_results", "tester_notes"}
PT_HISTORY_ROLES = {"previous_report"}

# ---------------------------------------------------------------------------
# Appendix 3 - official BSF severity lookup (D). Ordered pair, never score-only.
# key: (impact, likelihood)
# ---------------------------------------------------------------------------
SEVERITY_MATRIX = {
    (5, 5): "Very High", (5, 4): "High", (5, 3): "Medium", (5, 2): "Medium", (5, 1): "Low",
    (4, 5): "High", (4, 4): "High", (4, 3): "Medium", (4, 2): "Low", (4, 1): "Very Low",
    (3, 5): "Medium", (3, 4): "Medium", (3, 3): "Medium", (3, 2): "Low", (3, 1): "Very Low",
    (2, 5): "Medium", (2, 4): "Low", (2, 3): "Low", (2, 2): "Low", (2, 1): "Very Low",
    (1, 5): "Low", (1, 4): "Very Low", (1, 3): "Very Low", (1, 2): "Very Low", (1, 1): "Very Low",
}
SEVERITY_ORDER = ["Very High", "High", "Medium", "Low", "Very Low"]

IMPACT_LABELS = {5: "Very High", 4: "High", 3: "Moderate", 2: "Low", 1: "Very Low"}
LIKELIHOOD_LABELS = {5: "Almost Certain", 4: "Likely", 3: "Moderate", 2: "Rare", 1: "Very Rare"}

# Provisional NIST SP 800-30 inspired rubric (P) - shown to LLM 3 and analysts.
IMPACT_RUBRIC = {
    5: "Very High: severe loss, widespread sensitive-data exposure or critical service disruption.",
    4: "High: significant financial, operational, confidentiality or regulatory consequences.",
    3: "Moderate: meaningful but contained consequences.",
    2: "Low: limited consequences.",
    1: "Very Low: negligible consequences.",
}
LIKELIHOOD_RUBRIC = {
    5: "Almost Certain: evidence indicates an extremely probable incident.",
    4: "Likely: realistic threat with limited effective barriers.",
    3: "Moderate: plausible under certain conditions.",
    2: "Rare: unlikely given exposure and effective controls.",
    1: "Very Rare: evidence supports very low probability.",
}

# Section 4.1 treatment timelines (D) + provisional Very High -> Critical mapping (P)
TREATMENT_TIMELINES = {"Critical": "Immediate", "High": "1 month", "Medium": "3 months", "Low": "6 months"}
# Template inconsistency kept as-is: the count table / summary dropdown say "Very High", while the
# chart and the per-finding detail dropdown say "Critical". (P) mapping used only for those two places.
DETAIL_SEVERITY_LABEL = {"Very High": "Critical"}

ISRA_RISK_AREAS = ["Application Security", "Access Control", "Cryptography",
                   "Infrastructure Security", "Logging & Monitoring", "People", "Business Process"]

# ---------------------------------------------------------------------------
# Appendix 2 - application valuation (D unless marked P)
# ---------------------------------------------------------------------------
VALUATION_RULES = {
    "app_access": {"Internal": 1, "Internet Facing": 4, "basis": "D"},
    "financial": {"Non-Financial": 1, "Financial": 3, "basis": "D"},
    "confidentiality": {"Public": 1, "Internal Use": 2, "Confidential": 3, "Strictly Confidential": 4, "basis": "D"},
    "integrity": {"Low": 1, "High": 2, "basis": "D"},
    "availability": {"Normal": 1, "Critical": 2, "Mission Critical": 4, "basis": "D"},
    "transactional": {"Non-Transactional": 1, "Transactional": 4, "basis": "D"},
    "pci": {"Non-PCI": 1, "PCI": 3, "basis": "D"},
}
# users: internal 1-100=1, 101-500=2, 501+=3 (>5000 is P); external 1-100=1, 101-1000=2, 1001+=3 (1000 -> 2 is P)
CRITICALITY_BANDS = [("Low", 1, 11), ("Medium", 12, 16), ("High", 17, 22), ("Crown Jewel", 23, 27)]

# ---------------------------------------------------------------------------
# OWASP Top 10:2021 (P - edition chosen for template compatibility)
# ---------------------------------------------------------------------------
OWASP_2021 = {
    "A01": "Broken Access Control",
    "A02": "Cryptographic Failures",
    "A03": "Injection",
    "A04": "Insecure Design",
    "A05": "Security Misconfiguration",
    "A06": "Vulnerable and Outdated Components",
    "A07": "Identification and Authentication Failures",
    "A08": "Software and Data Integrity Failures",
    "A09": "Security Logging and Monitoring Failures",
    "A10": "Server-Side Request Forgery (SSRF)",
}
PT_SEVERITIES = ["Very High", "High", "Medium", "Low", "Info"]
PT_IMPACTS = ["Very High", "High", "Moderate", "Low", "Very Low"]
PT_LIKELIHOODS = ["Almost Certain", "Likely", "Moderate", "Rare", "Very Rare"]

PT_SEVERITY_CRITERIA = {
    "Very High": "Major impact and ease of exploitation.",
    "High": "Significant consequences with realistic exploitation conditions.",
    "Medium": "Meaningful consequences that may require additional conditions.",
    "Low": "Limited consequences, local/restricted exploitation or minor exposure.",
    "Info": "Informational observation without demonstrated material security impact (provisional).",
}
PT_IMPACT_CRITERIA = {
    "Very High": "Severe financial loss, extensive sensitive data exposure or major critical service disruption.",
    "High": "Significant financial, operational, regulatory or security consequences.",
    "Moderate": "Meaningful but contained consequences to specific users, functions or data.",
    "Low": "Limited consequences to a small portion of the application.",
    "Very Low": "Negligible business or security consequences.",
}
PT_LIKELIHOOD_CRITERIA = {
    "Almost Certain": "Highly probable under realistic conditions; strong supporting evidence.",
    "Likely": "Realistic exploitation conditions, limited effective protection.",
    "Moderate": "Possible but dependent on additional conditions.",
    "Rare": "Unusual circumstances or substantial existing restrictions.",
    "Very Rare": "Highly unlikely given demonstrated restrictions and evidence.",
}

# Seed vulnerability catalogue (P). Guidance only - never evidence, no default ratings.
PT_CATALOGUE_SEED = [
    {"id": "VC001", "version": "1.0", "name": "Weak Password Policy",
     "aliases": ["weak password", "password policy", "password complexity", "password expiry"],
     "owasp": "A07", "risk_area": "Application Security",
     "description_guidance": "Describe the specific password controls that were observed as unmet (length, complexity, history, expiry, first-login change).",
     "impact_guidance": "Weak passwords increase the chance of credential guessing or brute force leading to unauthorised account access.",
     "recommendation_guidance": "Enforce the applicable approved password requirements (length, complexity, history, expiry, first-login change).",
     "policy_refs": ["POL-PWD-EX"], "source": "PT template p.8", "approval": "provisional"},
    {"id": "VC002", "version": "1.0", "name": "Outdated JavaScript Libraries",
     "aliases": ["vulnerable and outdated components", "outdated library", "outdated version", "vulnerable & outdated version", "jquery", "out-of-date"],
     "owasp": "A06", "risk_area": "Application Security",
     "description_guidance": "Identify the observed component and version and the verified relevant weaknesses.",
     "impact_guidance": "Known weaknesses in outdated components may be exploitable (e.g. XSS, DoS) depending on how the component is used.",
     "recommendation_guidance": "Upgrade affected components to supported, secure releases and maintain a component inventory.",
     "policy_refs": [], "source": "PT template pp.9-11", "approval": "provisional"},
    {"id": "VC003", "version": "1.0", "name": "Weak SSL/TLS Cipher Suite",
     "aliases": ["weak cipher", "insecure ssl", "tls cipher", "weak and insecure ssl/tls cipher suite", "ssl/tls"],
     "owasp": "A02", "risk_area": "Application Security",
     "description_guidance": "Describe the observed protocol versions and cipher suites.",
     "impact_guidance": "Weak protocol or cipher configuration may weaken confidentiality of data in transit.",
     "recommendation_guidance": "Align TLS protocol and cipher configuration with the applicable cryptographic standard.",
     "policy_refs": ["POL-TLS-EX"], "source": "PT template pp.12-13", "approval": "provisional"},
    {"id": "VC004", "version": "1.0", "name": "Application Accessible over IP",
     "aliases": ["accessible via ip", "direct ip access", "access over ip"],
     "owasp": "A05", "risk_area": "Application Security",
     "description_guidance": "Describe the direct IP access observed and any control bypass or policy deviation.",
     "impact_guidance": "Direct IP access may bypass intended access architecture (e.g. host-based controls, certificates).",
     "recommendation_guidance": "Enforce the intended access architecture; restrict direct IP access.",
     "policy_refs": [], "source": "PT template pp.13-14", "approval": "provisional"},
    {"id": "VC005", "version": "1.0", "name": "Concurrent Sessions",
     "aliases": ["concurrent session", "concurrent login", "multiple sessions"],
     "owasp": "A05", "risk_area": "Application Security",
     "description_guidance": "Describe the confirmed concurrent sessions and the applicable restriction.",
     "impact_guidance": "Unrestricted concurrent sessions can hide misuse of a compromised account.",
     "recommendation_guidance": "Enforce the approved concurrent-session controls.",
     "policy_refs": [], "source": "PT template pp.15-16", "approval": "provisional"},
    {"id": "VC006", "version": "1.0", "name": "Improper Session Timeout",
     "aliases": ["session timeout", "session expiration", "inactivity timeout", "idle session"],
     "owasp": "A07", "risk_area": "Application Security",
     "description_guidance": "Describe the measured inactivity period and observed session behaviour.",
     "impact_guidance": "An unattended authenticated session may be used to perform unauthorised actions.",
     "recommendation_guidance": "Implement server-side inactivity-based session expiration in line with the applicable approved standard.",
     "policy_refs": ["POL-INACT-EX"], "source": "PT template pp.16-18", "approval": "provisional"},
]

# Sample-referenced requirements (P - example references pending verification)
PT_POLICY_REFS = {
    "POL-PWD-EX": {"text": "Password: minimum length 8; change on first login; not equal to user ID; differ from previous 10; regular users 60 days / administrators 30 days expiry; upper/lowercase, digit and special character.",
                   "source": "PT template example p.8", "status": "provisional"},
    "POL-INACT-EX": {"text": "Maximum session inactivity: 10 minutes (Application & Infrastructure Security Standard v7.1, as cited in example).",
                     "source": "PT template example pp.16-17", "status": "provisional"},
    "POL-TLS-EX": {"text": "TLS/cipher configuration per BSF Cryptography Standard V1.0 and NCA National Cryptographic Standards (as cited in example).",
                   "source": "PT template example pp.12-13", "status": "provisional"},
}
