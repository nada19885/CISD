"""Synthetic ISRA/PT states used by unit tests (hypothetical data only)."""


def ans(v, status="answered", fids=("F001",)):
    return {"value": v, "ai_value": v, "status": status, "fact_ids": list(fids), "evidence_block_ids": [],
            "explanation": "synthetic", "alternatives": [], "flags": [], "origin": "llm2_extraction", "overridden": False}


def isra_state():
    a = {
        "APP_NAME": ans("Digital Payment Portal"),
        "APP_DESC": ans("Customer portal for bill payments and transfers."),
        "APP_OWNER_GROUP": ans("Retail Banking Group"),
        "APP_PROD_URL": ans("https://pay.example.internal"),
        "APP_DRC_URL": ans(None, "unknown", ()),
        "APP_UAT_URL": ans("https://uat-pay.example.internal"),
        "APP_VERSION": ans("4.2"),
        "APP_VENDOR": ans("ExampleSoft"),
        "APP_VENDOR_SUPPORT": ans("Yes"),
        "APP_INTERFACES": ans("Web, API"),
        "APP_INTENDED_USERS": ans(["Public/ Customer", "Employee (Internal)"]),
        "APP_CARD_DATA": ans({"stores": "No", "processes": "No", "transmits": "No"}),
        "APP_BUILD": ans("Vendor Application/COTS Application"),
        "APP_ACCESS": ans("Internet Facing"),
        "APP_ACCESS_MGMT": ans("Local application administrator"),
        "APP_FINANCIAL": ans("Financial"),
        "APP_TRANSACTIONAL": ans("Transactional"),
        "APP_CONFIDENTIALITY": ans("Confidential"),
        "APP_INTEGRITY": ans("High"),
        "APP_USERS": ans({"internal": 40, "external": 500, "total": None}),
        "APP_WEBSERVER": ans("Apache 2.4"),
        "APP_LANGUAGE": ans("Java 17"),
        "APP_MIDDLEWARE": ans(None, "unknown", ()),
        "APP_BIA": ans("Critical"),
        "SUP_CRITICAL_INFRA": ans(None, "unknown", ()),
        "SUP_AD_INTEGRATED": ans("Hybrid"),
        "SUP_STORES_PASSWORDS": ans("Yes"),
        "SUP_STORES_OTP": ans("No"),
        "SUP_SENSITIVE_TRANSIT": ans("Yes"),
        "STAKEHOLDERS": ans({"business_owner": {"name": "Owner A", "business_area": "Retail"},
                             "technical_owner": {"name": "Tech B", "business_area": "ITD"}}),
        "DATA_ELEMENTS": ans([{"data_element": "Account Numbers", "category": "customer", "classification": "Strictly Confidential"},
                              {"data_element": "Name", "category": "customer", "classification": "Confidential"},
                              {"data_element": "Employee ID", "category": "staff", "classification": None}]),
        "SERVERS": ans([{"ip": "10.0.0.1", "hostname": "payweb01", "os": "RHEL 8", "environment": "Production", "role": "web"}]),
        "INTRO": ans("Digital Payment Portal lets customers pay bills.\nIt integrates with the core banking API."),
        "PROCESSES": ans([{"name": "Bill Payment", "purpose": "Customers pay utility bills.", "actors": "Customers",
                           "steps": ["Customer logs in", "Selects biller", "Confirms payment"],
                           "controls_implemented": ["Password authentication"], "controls_planned": ["OTP confirmation"],
                           "matrix": {"authentication": "implemented", "two_factor": "not_implemented", "maker_checker": "not_applicable",
                                      "log_monitoring": "unknown"}}]),
        "TECH_OBS": ans([{"statement": "Hosted over HTTPS with TLS 1.2.", "nature": "strength"},
                         {"statement": "Customer login uses password only.", "nature": "gap"}]),
        "VA_SUMMARY": ans(None, "unknown", ()),
        "PT_FINDINGS": ans([]),
        "HISTORY": ans([]),
        "AC01": ans({"value": "No", "detail": "Local accounts for customers"}),
        "AC02": ans({"value": "No", "detail": "Password only"}),
        "AC03": ans({"regular_days": 90, "admin_days": 90, "enforced": "Yes"}),
        "AC04": ans({"value": "Yes", "days": 14}),
        "AC05": ans({"value": "Yes", "days": 120}),
        "AC06": ans({"value": "No"}),
        "AC07": ans({"value": "Yes"}),
        "AC08": ans({"value": 4}),
        "AC09": ans({"value": "Yes"}),
        "CR01": ans({"applicable_data_present": "Yes", "protected": "Yes", "method": "Symmetric", "algorithm": "TLS 1.2", "key_length": "256"}),
        "CR02": ans({"applicable_data_present": "Yes", "protected": "No"}),
        "CR03": ans({"applicable_data_present": "Yes", "protected": "Yes", "algorithm": "bcrypt"}),
        "CR04": ans(None, "unknown", ()),
        "CR05": ans(None, "unknown", ()),
        "INF01": ans({"value": "Yes"}),
        "INF02": ans({"value": "No"}),
        "INF03": ans({"value": "Yes"}),
        "INF04": ans({"value": "No"}),
        "INF05": ans(None, "unknown", ()),
        "SC01": ans({"value": "No"}),
        "LM01": ans({"value": "Yes"}),
        "LM02": ans({"value": "No"}),
        "PD01": ans({"value": "Yes"}),
        "PD02": ans(None, "unknown", ()),
        "PD03": ans({"value": "No"}),
    }
    return {"assessment_id": "ATEST", "type": "isra", "name": "Digital Payment Portal", "revision": 3,
            "documents": [{"document_id": "D001", "filename": "Business_Q.xlsx", "role": "business_questionnaire", "sha256": "ab" * 32},
                          {"document_id": "D002", "filename": "Technical_Q.xlsx", "role": "technical_questionnaire", "sha256": "cd" * 32}],
            "assets": [], "facts": [{"fact_id": "F001", "attribute": "APP_NAME", "evidence": [], "assertion_type": "reported_current_state"}],
            "answers": a, "control_llm": {}, "control_overrides": {}, "findings": [], "residual_risks": [],
            "metadata": {"report_date": "12 Dec 2026", "doc_reference": None, "doc_history": [], "review_history": [],
                         "signoffs": {}, "qa": {}}, "stages": {}, "stale": {}}


def _sc(v, status="supported"):
    return {"value": v, "ai_value": v, "status": status, "reason": "", "fact_ids": ["F001"] if v else [],
            "origin": "llm2_extracted", "overridden": False}


def _rt(v, source="tester"):
    return {"value": v, "source": source if v else None, "status": "provided" if v else "pending",
            "reason": "", "fact_ids": []}


def pt_finding(fid, num, name, sev, imp, lik, owasp, ne=None, imp_src="tester", review="draft"):
    return {"finding_id": fid, "candidate_id": "C" + fid[2:], "name": name, "fact_ids": ["F002"],
            "verification_status": "confirmed",
            "confirmation": {"actor": "tester", "at": "2026-12-10T10:00:00Z", "note": "Verified in UAT", "scope": None},
            "fields": {"description": {"value": f"During testing in UAT, {name.lower()} was observed.", "status": "draft", "origin": "llm2"},
                       "impact_statement": {"value": "An attacker may be able to abuse this weakness, depending on account privileges.", "status": "draft", "origin": "llm2"},
                       "owasp": {"value": owasp, "status": "proposed" if owasp else "pending", "origin": "llm2"},
                       "recommendation": {"value": "Apply the applicable approved security standard.", "status": "proposed", "origin": "llm2"}},
            "ratings": {"severity": _rt(sev), "impact": _rt(imp, imp_src), "likelihood": _rt(lik, imp_src)},
            "risk_area": {"value": "Application Security", "source": "llm2_proposal"},
            "new_existing": {"value": ne, "source": "tester" if ne else None, "ref": None},
            "catalogue_match": {"status": "exact", "id": None, "candidates": []},
            "evidence_assets": [], "review_status": review, "stale": False, "history": [], "order": num}


def pt_state():
    scope = {"app_name": _sc("Treasury Dealing Platform"), "test_url": _sc("https://tdp-uat.example.internal/login"),
             "mode": _sc("Application Penetration Testing"), "app_access": _sc("Internal Application"),
             "testing_type": _sc("Grey Box"), "scope": _sc("Full Application"),
             "duration": _sc({"start": "2026-12-01", "end": "2026-12-05"}), "ip": _sc("10.0.5.20"),
             "environment": _sc("UAT"), "location": _sc("BSF premises"), "completion": _sc("Completed"),
             "short_name": _sc(None, "unknown")}
    findings = [pt_finding("PT001", 1, "Weak password policy", "High", "High", "Likely", "A07", ne="New"),
                pt_finding("PT002", 2, "Improper Session Timeout", "Medium", None, None, "A07"),
                pt_finding("PT003", 3, "Concurrent session", None, "Moderate", "Likely", None, imp_src="llm2_proposal")]
    return {"assessment_id": "APT", "type": "pt", "name": "TDP Grey Box", "revision": 5,
            "documents": [{"document_id": "D001", "filename": "results.xlsx", "role": "testing_results", "sha256": "ef" * 32}],
            "assets": [], "facts": [{"fact_id": "F001", "evidence": []}, {"fact_id": "F002", "evidence": []}],
            "metadata": {"report_date": "2026-12-12", "doc_reference": None,
                         "doc_history": [{"date": "2026-12-12", "version": "1.0", "name": "Test Author", "action": "Author"}],
                         "review_history": [], "signoffs": {"technical_owner": {"name": "Tech Owner"}}, "qa": {},
                         "test_completed": True},
            "pt": {"candidates": [], "findings": findings, "scope": scope,
                   "tools": [{"name": "Burp Suite Professional", "version": "2026.1", "description": "Intercepting proxy used for manual testing.", "status": "confirmed"},
                             {"name": "Nmap", "version": None, "description": "Port and service discovery.", "status": "proposed"}]},
            "stages": {}, "stale": {}}
