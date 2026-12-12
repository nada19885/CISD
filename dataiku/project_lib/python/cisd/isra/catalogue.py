"""
ISRA field and control catalogue (derived from CISD ISRA template V0.1 and the
ISRA implementation blueprint). Stable IDs are engineering identifiers, not
original CISD IDs.

answer types
    text      free text
    narrative short evidence-grounded paragraph(s)
    enum      one of `allowed`
    multi     subset of `allowed`
    int       integer
    users     {"internal": int|null, "external": int|null, "total": int|null}
    card      {"stores": Y/N/null, "processes": Y/N/null, "transmits": Y/N/null}
    yesno     "Yes" | "No"  (+ optional detail)
    periods   {"regular_days": int|null, "admin_days": int|null}
    days      integer threshold in days
    crypto    {"protected": Yes/No, "method": str, "algorithm": str, "key_length": str}
    list      list of objects (schema in `item_schema`)
    object    object (schema in `item_schema`)
"""

YES_NO = ["Yes", "No"]

# ---------------------------------------------------------------------------
# Section 2.2 application information (23 template rows) + supporting facts
# ---------------------------------------------------------------------------
APP_FIELDS = [
    {"id": "APP_NAME", "row": 1, "label": "Application Name", "type": "text", "src": "B/T",
     "q": "What is the application's canonical name?"},
    {"id": "APP_DESC", "row": 2, "label": "Application and business objective Description", "type": "narrative", "src": "B",
     "q": "Short description of the application and its business objective (current state; distinguish proposed functionality)."},
    {"id": "APP_OWNER_GROUP", "row": 3, "label": "Business Owner Group Name", "type": "text", "src": "B",
     "q": "Which business group owns the application?"},
    {"id": "APP_PROD_URL", "row": 4, "label": "Application Production URL", "type": "text", "src": "T",
     "q": "Production URL of the application."},
    {"id": "APP_DRC_URL", "row": 5, "label": "Application DRC URL", "type": "text", "src": "T",
     "q": "DRC (disaster recovery) URL of the application."},
    {"id": "APP_UAT_URL", "row": 6, "label": "Application UAT URL", "type": "text", "src": "T",
     "q": "UAT URL of the application."},
    {"id": "APP_VERSION", "row": 7, "label": "Application Version", "type": "text", "src": "T",
     "q": "Application version."},
    {"id": "APP_VENDOR", "row": 8, "label": "Application Vendor Name (COTS/Vendor provided)", "type": "text", "src": "T",
     "q": "Vendor name, or 'In-house' if confirmed developed in-house."},
    {"id": "APP_VENDOR_SUPPORT", "row": 9, "label": "Vendor Support Available", "type": "enum", "allowed": YES_NO, "src": "T",
     "q": "Is vendor support available?"},
    {"id": "APP_INTERFACES", "row": 10, "label": "Application Access Interfaces", "type": "text", "src": "T",
     "q": "Access interfaces as reported (web, API, mobile, desktop, database, file transfer ...)."},
    {"id": "APP_INTENDED_USERS", "row": 11, "label": "Who are the intended users of the application?", "type": "multi",
     "allowed": ["Public/ Customer", "Employee (Internal)", "Employee (External)", "Service Provider/ Third Party"], "src": "B/T",
     "q": "Intended users of the application (select all that apply)."},
    {"id": "APP_CARD_DATA", "row": 12, "label": "Application stores, processes or transmits card data", "type": "card", "src": "B/T",
     "q": "Does the application store / process / transmit debit or credit card data? Answer each separately."},
    {"id": "APP_BUILD", "row": 13, "label": "Application-Building Approach", "type": "text", "src": "T",
     "q": "Application building approach (e.g. Vendor Application/COTS, in-house developed, customised vendor product)."},
    {"id": "APP_ACCESS", "row": 14, "label": "Application Access", "type": "enum", "allowed": ["Internal", "Internet Facing"], "src": "B/T",
     "q": "Is the application Internal (BSF LAN/WAN only) or Internet Facing?"},
    {"id": "APP_ACCESS_MGMT", "row": 15, "label": "Access Management", "type": "text", "src": "T",
     "q": "Which team / mechanism manages user access (e.g. CISD Access & Key Management, local application admin)?"},
    {"id": "APP_FINANCIAL", "row": 16, "label": "Nature of Application - Financial", "type": "enum", "allowed": ["Financial", "Non-Financial"], "src": "B",
     "q": "Does the application contain/process financial information (Financial) or not (Non-Financial)?"},
    {"id": "APP_TRANSACTIONAL", "row": 16, "label": "Nature of Application - Transactional", "type": "enum", "allowed": ["Transactional", "Non-Transactional"], "src": "B",
     "q": "Does the application perform transactions (Transactional) or not (Non-Transactional)?"},
    {"id": "APP_CONFIDENTIALITY", "row": 17, "label": "Confidentiality", "type": "enum",
     "allowed": ["Public", "Internal Use", "Confidential", "Strictly Confidential"], "src": "B/T",
     "q": "Highest classification of data in the application."},
    {"id": "APP_INTEGRITY", "row": 18, "label": "Data Integrity", "type": "enum", "allowed": ["High", "Low"], "src": "B/T",
     "q": "Does the application handle information that requires a HIGH level of integrity (High) or not (Low)?"},
    {"id": "APP_USERS", "row": 19, "label": "No. of users in the application", "type": "users", "src": "B/T",
     "q": "Number of users, split into internal (employees) and external/public (customers, third parties). Give total only if the split is not stated."},
    {"id": "APP_WEBSERVER", "row": 20, "label": "Web server (IIS, Apache etc) with version", "type": "text", "src": "T",
     "q": "Web server product and version."},
    {"id": "APP_LANGUAGE", "row": 21, "label": "Programming language with Version", "type": "text", "src": "T",
     "q": "Programming language(s) and version(s)."},
    {"id": "APP_MIDDLEWARE", "row": 22, "label": "Middleware", "type": "text", "src": "T",
     "q": "Middleware components and versions."},
    {"id": "APP_BIA", "row": 23, "label": "Application criticality Rating as per BCM BIA", "type": "enum",
     "allowed": ["Normal", "Critical", "Mission Critical"], "src": "B/BCM",
     "q": "Availability / criticality rating per BCM BIA."},
    # ---- supporting facts used by rules (not printed as their own row) ----
    {"id": "SUP_CRITICAL_INFRA", "row": None, "label": "Designated critical infrastructure", "type": "enum", "allowed": YES_NO, "src": "B",
     "q": "Is the application explicitly designated as critical infrastructure? Do NOT infer this from the BCM BIA rating."},
    {"id": "SUP_AD_INTEGRATED", "row": None, "label": "Authentication integrated with Active Directory", "type": "enum",
     "allowed": ["Yes", "No", "Hybrid"], "src": "T",
     "q": "Is user authentication integrated with Active Directory? 'Hybrid' if some local application accounts also exist."},
    {"id": "SUP_STORES_PASSWORDS", "row": None, "label": "Application stores user passwords", "type": "enum", "allowed": YES_NO, "src": "T",
     "q": "Does the application store customer or BSF user passwords itself (local accounts)?"},
    {"id": "SUP_STORES_OTP", "row": None, "label": "Application stores OTP in database", "type": "enum", "allowed": YES_NO, "src": "T",
     "q": "Does the application store OTP values in a database?"},
    {"id": "SUP_SENSITIVE_TRANSIT", "row": None, "label": "Confidential data transmitted between components", "type": "enum", "allowed": YES_NO, "src": "T",
     "q": "Is Confidential/Strictly Confidential data transmitted between application components?"},
]

STAKEHOLDER_ROLES = [
    ("business_owner", "Business Owner"),
    ("technical_owner", "Technical Owner"),
    ("server_admin", "Server Administrator"),
    ("dba", "Database Administrator"),
    ("cisd_rep", "CISD team"),
]

STRUCTURED_FIELDS = [
    {"id": "SERVERS", "section": "2.2", "type": "list", "label": "Application servers",
     "q": "One record per actual server/role/environment.",
     "item_schema": {"ip": "str", "hostname": "str", "os": "str", "db_schema": "str", "db_version": "str",
                     "environment": "Production|UAT|DRC|other", "role": "web|app|db|load balancer|other"}},
    {"id": "STAKEHOLDERS", "section": "2.3", "type": "object", "label": "Stakeholders",
     "q": "Names and business areas of the stakeholders from real records. Never reuse sample names.",
     "item_schema": {k: {"name": "str", "business_area": "str"} for k, _ in STAKEHOLDER_ROLES}},
    {"id": "DATA_ELEMENTS", "section": "2.4", "type": "list", "label": "Data elements",
     "q": "Data elements actually collected/stored/processed, their category and their stated classification.",
     "item_schema": {"data_element": "str", "category": "customer|staff|other",
                     "classification": "Strictly Confidential|Confidential|Internal|Public|null", "classification_stated": "bool"}},
    {"id": "INTRO", "section": "2.1", "type": "narrative", "label": "Introduction to application",
     "q": "Short description of purpose, main functions, business objectives and interfaces (current vs proposed distinguished)."},
    {"id": "PROCESSES", "section": "2.6", "type": "list", "label": "Business processes",
     "q": "Each actual business process with ordered steps and implemented controls. Planned controls are listed separately.",
     "item_schema": {"name": "str", "purpose": "str", "actors": "str", "steps": ["str"],
                     "controls_implemented": ["str"], "controls_planned": ["str"],
                     "matrix": {"authentication": "implemented|not_implemented|not_applicable|unknown",
                                "two_factor": "...", "physical_verification": "...", "maker_checker": "...",
                                "centralized_access": "...", "ad_integration": "...", "log_monitoring": "..."}}},
    {"id": "TECH_OBS", "section": "2.7", "type": "list", "label": "Technical observations",
     "q": "Supported technical observations (strengths and gaps) from kickoff, questionnaires and architecture evidence. No severity.",
     "item_schema": {"statement": "str", "nature": "strength|gap|neutral"}},
    {"id": "VA_SUMMARY", "section": "2.15", "type": "object", "label": "VA & configuration scan summary",
     "q": "Counts from the actual VA/configuration scan report only. Missing report is not zero.",
     "item_schema": {"report_available": "bool", "critical": "int|null", "high": "int|null", "medium": "int|null",
                     "counting_unit": "str", "notes": "str"}},
    {"id": "PT_FINDINGS", "section": "2.16.1", "type": "list", "label": "Penetration testing findings",
     "q": "Tester-confirmed findings from the actual PT report. Preserve original ratings; null when absent.",
     "item_schema": {"name": "str", "severity": "str|null", "impact": "str|null", "likelihood": "str|null",
                     "new_existing": "New|Existing|null"}},
    {"id": "HISTORY", "section": "3", "type": "list", "label": "Historical findings",
     "q": "Previously reported ISRA risks for this application (id, title, status).",
     "item_schema": {"risk_id": "str", "title": "str", "status": "str"}},
]

PROCESS_MATRIX_COLUMNS = [
    ("authentication", "Authentication & Verification"),
    ("two_factor", "2FA (OTP) (Token)"),
    ("physical_verification", "Physical Verification"),
    ("maker_checker", "Maker-Checker"),
    ("centralized_access", "Centralized Access Mgmt."),
    ("ad_integration", "AD Integration"),
    ("log_monitoring", "Log Monitoring"),
]

# ---------------------------------------------------------------------------
# 25 security-control questions (Sections 2.9 - 2.14). `table` = template table index.
# ---------------------------------------------------------------------------
CONTROLS = [
    # 2.9 Access Control (template table 9)
    {"id": "AC01", "section": "2.9", "area": "Access Control", "type": "yesno",
     "q": "Is BSF user ID/sign on ID used to access the application? (Applicable to internal applications)"},
    {"id": "AC02", "section": "2.9", "area": "Access Control", "type": "yesno",
     "q": "Does the application enforce Multi Factor Authentication (MFA) for electronic banking systems, and customer facing systems such as SMS based on OTP or tokens along with the password?"},
    {"id": "AC03", "section": "2.9", "area": "Access Control", "type": "periods",
     "q": "Is the application password required to be changed after 60 days for a regular user and 30 days for an Application Admin? (Applicable to applications not integrated with AD)"},
    {"id": "AC04", "section": "2.9", "area": "Access Control", "type": "days",
     "q": "If the new user does not login for 14 consecutive days or more, is the account disabled? (Applicable to applications not integrated with AD)"},
    {"id": "AC05", "section": "2.9", "area": "Access Control", "type": "days",
     "q": "Is the user account that is inactive for a maximum period of 90 days disabled automatically by application? (Applicable to applications not integrated with AD)"},
    {"id": "AC06", "section": "2.9", "area": "Access Control", "type": "yesno",
     "q": "Are the group/user profiles in the application defined and documented?"},
    {"id": "AC07", "section": "2.9", "area": "Access Control", "type": "yesno",
     "q": "Is there a role-based access defined for business functions in the application?"},
    {"id": "AC08", "section": "2.9", "area": "Access Control", "type": "int",
     "q": "How many roles of access in the application?"},
    {"id": "AC09", "section": "2.9", "area": "Access Control", "type": "yesno",
     "q": "Is there a Maker/Checker functionality for the processes?"},
    # 2.10 Cryptography (table 10)
    {"id": "CR01", "section": "2.10", "area": "Cryptography", "type": "crypto",
     "q": "Are all Strictly Confidential/Confidential data encrypted (in transit) between application components? If YES: encryption method, algorithm, key length (production evidence)."},
    {"id": "CR02", "section": "2.10", "area": "Cryptography", "type": "crypto",
     "q": "Are all Strictly Confidential/Confidential data encrypted (at rest) in the database and/or in other application components? If YES: encryption method, algorithm, key length (production evidence)."},
    {"id": "CR03", "section": "2.10", "area": "Cryptography", "type": "crypto",
     "q": "If the application stores customer & BSF users' password, is password stored encrypted? If YES: method, algorithm, key length."},
    {"id": "CR04", "section": "2.10", "area": "Cryptography", "type": "crypto",
     "q": "If the application stores OTP in database, is OTP stored encrypted? If YES: method, algorithm, key length."},
    {"id": "CR05", "section": "2.10", "area": "Cryptography", "type": "crypto",
     "q": "If the application stores card data, is card data stored encrypted? If YES: method, algorithm, key length."},
    # 2.11 Infrastructure Security (table 11)
    {"id": "INF01", "section": "2.11", "area": "Infrastructure Security", "type": "yesno",
     "q": "Is the application 3-tier architecture, where Webserver, App server and Database server are segregated? (Applicable for Crown Jewels and Internet Facing applications)"},
    {"id": "INF02", "section": "2.11", "area": "Infrastructure Security", "type": "yesno",
     "q": "Is the application use insecure protocols such as Telnet, FTP etc. between application components?"},
    {"id": "INF03", "section": "2.11", "area": "Infrastructure Security", "type": "yesno",
     "q": "If the application is customer facing, is Web Application Firewall (WAF) deployed?"},
    {"id": "INF04", "section": "2.11", "area": "Infrastructure Security", "type": "yesno",
     "q": "Does the application use share folders for any kind of data storage or transfer? If yes, is the data in the share folder Strictly Confidential/Confidential?"},
    {"id": "INF05", "section": "2.11", "area": "Infrastructure Security", "type": "yesno",
     "q": "If the application is PCI, is the application hosted in the PCI segment?"},
    # 2.12 Source code review (table 12)
    {"id": "SC01", "section": "2.12", "area": "Application Security", "type": "yesno",
     "q": "Is the application source code certified by CISD"},
    # 2.13 Logging and monitoring (table 13)
    {"id": "LM01", "section": "2.13", "area": "Logging & Monitoring", "type": "yesno",
     "q": "Is the application integrated with SIEM (ArcSight) for application monitoring? (Applicable for Crown Jewels and Internet Facing applications)"},
    {"id": "LM02", "section": "2.13", "area": "Logging & Monitoring", "type": "yesno",
     "q": "Is the application database integrated with (Guardium) for database monitoring? (Applicable for Crown Jewels applications)"},
    # 2.14 People dimension (table 14)
    {"id": "PD01", "section": "2.14", "area": "People", "type": "yesno",
     "q": "Have the users supporting this application/system completed the required cybersecurity training programs?"},
    {"id": "PD02", "section": "2.14", "area": "People", "type": "text",
     "q": "What accounts and access rights are held by the technical users supporting this application? (List all the technical users, if applicable)"},
    {"id": "PD03", "section": "2.14", "area": "People", "type": "yesno",
     "q": "Is there more than one resource capable of supporting this application (to avoid key-person dependency)?"},
]

CONTROL_SECTIONS = {
    "2.9": {"title": "Access Control", "table": 9},
    "2.10": {"title": "Cryptography", "table": 10},
    "2.11": {"title": "Infrastructure Security", "table": 11},
    "2.12": {"title": "Source Code Review", "table": 12},
    "2.13": {"title": "Logging and Monitoring", "table": 13},
    "2.14": {"title": "People Dimension", "table": 14},
}

# Reference wording for the five example findings in the template (P - reference only,
# never generated automatically; used only as drafting guidance or as a stub when a
# confirmed gap has no drafted finding yet).
REFERENCE_FINDINGS = {
    "SC01": {"title": "Source code is not certified.", "risk_area": "Application Security",
             "recommendation": "Technical owner should get the application source code reviewed and certified by the CISD Application Security team (or provide applicable vendor assurance)."},
    "AC_MGMT": {"title": "Application is not managed by CISD Access & Key Management Team.", "risk_area": "Access Control",
                "recommendation": "User access management for the application should be handed over to the CISD Access & Key Management team."},
    "AC02": {"title": "MFA is not implemented for customer facing access.", "risk_area": "Access Control",
             "recommendation": "Implement multi-factor authentication for customer-facing access and verify it in production."},
    "AC06": {"title": "Application user groups/profiles are not documented by Business owner/Technical owner.", "risk_area": "Access Control",
             "recommendation": "All roles and profiles should be clearly documented and approved by the business and technical owners."},
    "AC03": {"title": "Password is not changed after 60 days.", "risk_area": "Access Control",
             "recommendation": "Application must enforce password change every 60 days for regular users and 30 days for administrators."},
}

QA_ITEMS = ["Document Control", "Executive Summary", "Application Risk Assessment", "Application Security Valuation",
            "Application Architecture", "Application Business Process Review",
            "Security Controls for Critical Business Processes", "Application Risk Assessment Findings",
            "Technical Questionnaire", "Business Questionnaire"]


def control_by_id(cid):
    for c in CONTROLS:
        if c["id"] == cid:
            return c
    return None


def field_by_id(fid):
    for f in APP_FIELDS + STRUCTURED_FIELDS:
        if f["id"] == fid:
            return f
    return None


# Neutral gap titles used only for placeholder ("stub") findings created for Non-Compliant
# controls that the risk assessment did not yet cover. They restate the control gap and add
# no facts; the analyst/LLM3 drafting replaces them with the evidenced finding wording.
GAP_TITLES = {
    "AC01": "Application does not use BSF user ID / single sign-on",
    "AC02": "Multi-Factor Authentication is not enforced",
    "AC03": "Password change period does not meet the 60/30-day requirement",
    "AC04": "New accounts not used for 14 days are not disabled",
    "AC05": "Inactive accounts are not disabled after 90 days",
    "AC06": "Application user groups/profiles are not defined and documented",
    "AC07": "Role-based access is not defined for business functions",
    "AC08": "Application access roles are not defined",
    "AC09": "Maker/Checker is not implemented for business processes",
    "CR01": "Sensitive data is not adequately encrypted in transit",
    "CR02": "Sensitive data is not encrypted at rest",
    "CR03": "Passwords are not stored using a strong protected format",
    "CR04": "OTP values are not stored encrypted",
    "CR05": "Card data is not stored encrypted",
    "INF01": "Application tiers are not segregated (3-tier architecture)",
    "INF02": "Insecure protocols are used between application components",
    "INF03": "Web Application Firewall is not deployed for the customer-facing application",
    "INF04": "Sensitive data is stored or transferred through shared folders",
    "INF05": "PCI application is not hosted in the PCI segment",
    "SC01": "Application source code is not certified by CISD",
    "LM01": "Application is not integrated with SIEM",
    "LM02": "Application database is not integrated with database activity monitoring",
    "PD01": "Support users have not completed the required cybersecurity training",
    "PD02": "Technical users' accounts and access rights are not documented",
    "PD03": "Key-person dependency for application support",
}
