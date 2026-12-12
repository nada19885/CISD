"""
Builds hypothetical sample documents for local testing (no real bank data).

    python local_dev/make_samples.py [out_dir]

The mock LLM reads `KEY: value` lines, so the samples are written that way. With the real
LLM Mesh model you would upload the real questionnaires (xlsx/docx/pdf) instead.
"""
import json
import os
import sys

from docx import Document

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tests"))

BUSINESS_KEYS = ["APP_NAME", "APP_DESC", "APP_OWNER_GROUP", "APP_PROD_URL", "APP_UAT_URL", "APP_VERSION", "APP_VENDOR",
                 "APP_VENDOR_SUPPORT", "APP_INTENDED_USERS", "APP_CARD_DATA", "APP_FINANCIAL", "APP_TRANSACTIONAL",
                 "APP_CONFIDENTIALITY", "APP_INTEGRITY", "APP_USERS", "APP_BIA", "STAKEHOLDERS", "DATA_ELEMENTS",
                 "INTRO", "PROCESSES"]


def _doc(path, title, lines):
    d = Document()
    d.add_paragraph(title)
    for ln in lines:
        d.add_paragraph(ln)
    d.save(path)
    return path


def _line(k, v):
    return f"{k}: {v if isinstance(v, str) else json.dumps(v)}"


def make(out):
    from synthetic import isra_state
    os.makedirs(out, exist_ok=True)
    st = isra_state()
    vals = {k: a["value"] for k, a in st["answers"].items() if a["status"] == "answered"}
    biz = [_line(k, vals[k]) for k in BUSINESS_KEYS if k in vals]
    tech = [_line(k, v) for k, v in vals.items() if k not in BUSINESS_KEYS]
    files = {
        "isra_business_questionnaire.docx": _doc(os.path.join(out, "isra_business_questionnaire.docx"),
                                                 "Business questionnaire (hypothetical)", biz),
        "isra_technical_questionnaire.docx": _doc(os.path.join(out, "isra_technical_questionnaire.docx"),
                                                  "Technical questionnaire (hypothetical)", tech),
        # a scope questionnaire that MENTIONS a vulnerability: it must never become a finding
        "pt_scope_questionnaire.docx": _doc(os.path.join(out, "pt_scope_questionnaire.docx"), "PT scope (hypothetical)", [
            "APPLICATION NAME: Treasury Dealing Platform", "SHORT NAME: TDP",
            "TEST URL: https://tdp-uat.example.internal", "MODE: Application Penetration Testing",
            "APPLICATION ACCESS: Internal Application", "TESTING TYPE: Grey Box", "SCOPE: Full Application",
            "IP ADDRESS: 10.20.30.40", "ENVIRONMENT: UAT", "LOCATION: BSF premises",
            "FINDING: SQL injection | severity: Very High | observation: mentioned in a questionnaire only"]),
        "pt_testing_results.docx": _doc(os.path.join(out, "pt_testing_results.docx"), "Tester results (hypothetical)", [
            "START DATE: 2026-12-01", "END DATE: 2026-12-05", "COMPLETION: Completed",
            "FINDING: Weak password policy | severity: High | impact: High | likelihood: Likely | observation: "
            "the application accepted the 6-character password 'abc123' on the change-password page",
            "FINDING: Session not invalidated after logout | severity: Medium | observation: "
            "the session cookie remained valid for 30 minutes after logout",
            "FINDING: Verbose error messages | observation: stack traces are returned on malformed requests",
            "ALERT: Missing X-Frame-Options header (scanner, unverified)",
            "TOOL: Burp Suite Professional", "TOOL: Nmap"]),
        "cr_sample.docx": _doc(os.path.join(out, "cr_sample.docx"), "Change Request (hypothetical)", [
            "CR-0000: expose the account statement API to the mobile channel.",
            "New REST endpoint /statements, OAuth2 client credentials, data: account number, balance."]),
        "brd_sample.docx": _doc(os.path.join(out, "brd_sample.docx"), "BRD (hypothetical)", [
            "Customers must authenticate with MFA (password + OTP).", "Statements are stored encrypted at rest."]),
    }
    import pandas as pd
    q = os.path.join(out, "gap_questionnaire.xlsx")
    pd.DataFrame({"Question": ["Is MFA enforced?", "Is data encrypted at rest?"], "Answer": ["No", "Yes"]}).to_excel(q, index=False)
    files["gap_questionnaire.xlsx"] = q
    return files


if __name__ == "__main__":
    for k, v in make(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "samples")).items():
        print(v)
