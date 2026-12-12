"""
ISRA deterministic rules (Python, no LLM):
  * Appendix 2 application valuation + Crown Jewel overrides
  * applicability and deterministic compliance for the 25 controls
  * Appendix 3 severity lookup (ordered pair)
Each output carries the rule id, basis (D/P) and an explanation so the UI can
show the calculation behind every value.
"""
import re

from ..config import CRITICALITY_BANDS, IMPACT_LABELS, LIKELIHOOD_LABELS, RULESET_VERSION, SEVERITY_MATRIX, VALUATION_RULES
from ..util import to_yesno
from .answers import control_value, eff, eff_enum, users
from .catalogue import CONTROLS


# ---------------------------------------------------------------------------
# Severity (Appendix 3) - exact pairwise lookup
# ---------------------------------------------------------------------------
def severity(impact, likelihood):
    try:
        i, l = int(impact), int(likelihood)
    except (TypeError, ValueError):
        return None, None
    if not (1 <= i <= 5 and 1 <= l <= 5):
        return None, None
    return SEVERITY_MATRIX[(i, l)], i * l


def rating_label(kind, n):
    if n is None:
        return None
    return (IMPACT_LABELS if kind == "impact" else LIKELIHOOD_LABELS).get(int(n))


# ---------------------------------------------------------------------------
# Valuation (Appendix 2)
# ---------------------------------------------------------------------------
def _band(score):
    for name, lo, hi in CRITICALITY_BANDS:
        if lo <= score <= hi:
            return name
    return "Low" if score < 1 else "Crown Jewel"


def _internal_rating(n):
    if n is None or n <= 0:
        return None, None
    if n <= 100:
        return 1, "D"
    if n <= 500:
        return 2, "D"
    return 3, ("P" if n > 5000 else "D")


def _external_rating(n):
    if n is None or n <= 0:
        return None, None
    if n <= 100:
        return 1, "D"
    if n < 1000:
        return 2, "D"
    if n == 1000:
        return 2, "P"  # overlap 101-1000 vs 1000+ resolved to 2 (P)
    return 3, "D"


def users_rating(state):
    """Returns (display value, rating|None, [min,max], basis, note). Unknown count is never zero."""
    u = users(state)
    intended = eff(state, "APP_INTENDED_USERS") or []
    if isinstance(intended, str):
        intended = [intended]
    low = [str(x).lower() for x in intended]
    has_ext = any(k in x for x in low for k in ("public", "customer", "third", "external", "service provider"))
    has_int = any("internal" in x for x in low)
    ri, bi = _internal_rating(u["internal"])
    rx, bx = _external_rating(u["external"])
    if ri is not None or rx is not None:
        known = [x for x in (ri, rx) if x is not None]
        rating = max(known)
        basis = "P" if (ri is not None and rx is not None) or "P" in (bi, bx) else "D"
        parts = []
        if u["internal"]:
            parts.append(f"{u['internal']} internal")
        if u["external"]:
            parts.append(f"{u['external']} external")
        value = " / ".join(parts)
        note = "Mixed populations: maximum of both ratings (P)." if len(known) == 2 else ""
        missing = (ri is None and has_int) or (rx is None and has_ext)
        if missing and rating < 3:
            return value, None, [rating, 3], "P", (note + " A population count is missing; unknown count is not zero.").strip()
        return value, rating, [rating, rating], basis, note
    if u["total"]:
        value = str(u["total"])
        if has_ext and not has_int:
            r, b = _external_rating(u["total"])
            return value, r, [r, r], b, "Total applied to the external/public scale (intended users)."
        if has_int and not has_ext:
            r, b = _internal_rating(u["total"])
            return value, r, [r, r], b, "Total applied to the internal scale (intended users)."
        a, _ = _internal_rating(u["total"])
        b, _ = _external_rating(u["total"])
        if a == b:
            return value, a, [a, a], "P", "Population split unknown; both scales give the same rating (P)."
        return value, None, [min(a, b), max(a, b)], "P", "Population split unknown and scales differ; analyst must confirm."
    return None, None, [1, 3], "D", ""


def pci_status(state):
    v = eff(state, "APP_CARD_DATA")
    if v is None:
        return None, {}
    if isinstance(v, str):
        yn = to_yesno(v)
        return ({"Yes": "PCI", "No": "Non-PCI"}.get(yn), {"any": yn})
    flags = {k: to_yesno(v.get(k)) for k in ("stores", "processes", "transmits")}
    if any(x == "Yes" for x in flags.values()):
        return "PCI", flags
    if all(x == "No" for x in flags.values()):
        return "Non-PCI", flags
    return None, flags


def compute_valuation(state):
    params = []

    def add(key, label, value, rating, basis, source, note=""):
        rule = VALUATION_RULES.get(key, {})
        options = [v for k, v in rule.items() if k != "basis"] or [1, 3]
        params.append({"key": key, "label": label, "value": value, "rating": rating,
                       "status": "known" if rating is not None else "unknown",
                       "range": [rating, rating] if rating is not None else [min(options), max(options)],
                       "basis": basis, "source_question": source, "note": note})

    acc = eff_enum(state, "APP_ACCESS", ["Internal", "Internet Facing"])
    add("app_access", "Application Access", acc, VALUATION_RULES["app_access"].get(acc), "D", "APP_ACCESS")
    fin = eff_enum(state, "APP_FINANCIAL", ["Non-Financial", "Financial"])
    add("financial", "Financial or Non-Financial", fin, VALUATION_RULES["financial"].get(fin), "D", "APP_FINANCIAL")

    # users
    value, rating, rng, basis, note = users_rating(state)
    add("users", "Number of Users/Customers", value, rating, basis, "APP_USERS", note)
    params[-1]["range"] = rng

    conf = eff_enum(state, "APP_CONFIDENTIALITY", ["Strictly Confidential", "Confidential", "Internal Use", "Public"])
    add("confidentiality", "Confidentiality", conf, VALUATION_RULES["confidentiality"].get(conf), "D", "APP_CONFIDENTIALITY")
    integ = eff_enum(state, "APP_INTEGRITY", ["High", "Low"])
    add("integrity", "Integrity", f"{integ} Integrity" if integ else None, VALUATION_RULES["integrity"].get(integ), "D", "APP_INTEGRITY")
    bia = eff_enum(state, "APP_BIA", ["Mission Critical", "Critical", "Normal"])
    add("availability", "Criticality Rating as per BCM BIA", bia, VALUATION_RULES["availability"].get(bia), "D", "APP_BIA")
    tr = eff_enum(state, "APP_TRANSACTIONAL", ["Non-Transactional", "Transactional"])
    add("transactional", "Transactional", tr, VALUATION_RULES["transactional"].get(tr), "D", "APP_TRANSACTIONAL")
    pci, _ = pci_status(state)
    add("pci", "PCI", pci, VALUATION_RULES["pci"].get(pci), "D", "APP_CARD_DATA")

    lo = sum(p["range"][0] for p in params)
    hi = sum(p["range"][1] for p in params)
    complete = all(p["status"] == "known" for p in params)
    asset_value = lo if complete else None
    numeric_class = _band(lo) if complete else (_band(lo) if _band(lo) == _band(hi) else None)

    ci = eff_enum(state, "SUP_CRITICAL_INFRA", ["Yes", "No"])
    overrides = [
        {"rule": "VAL-CJ-TRANSACTIONAL (D)", "label": "Application is Transactional",
         "triggered": None if tr is None else tr == "Transactional"},
        {"rule": "VAL-CJ-INTERNET (D)", "label": "Application is Internet Facing",
         "triggered": None if acc is None else acc == "Internet Facing"},
        {"rule": "VAL-CJ-CRITINFRA (D)", "label": "Designated Critical Infrastructure (not inferred from BIA)",
         "triggered": None if ci is None else ci == "Yes"},
    ]
    explanation = []
    if any(o["triggered"] for o in overrides):
        criticality, status = "Crown Jewel", "final"
        explanation.append("Crown Jewel by documented override: " + ", ".join(o["label"] for o in overrides if o["triggered"]) + ".")
    elif numeric_class == "Crown Jewel":
        criticality, status = "Crown Jewel", "final"
        explanation.append(f"Asset value {lo}-{hi} is in the Crown Jewel band (23-27).")
    elif numeric_class is not None and all(o["triggered"] is False for o in overrides):
        criticality, status = numeric_class, "final"
        explanation.append(f"Asset value {'= ' + str(asset_value) if complete else f'range {lo}-{hi}'} -> {numeric_class}; no Crown Jewel override applies.")
    else:
        criticality, status = None, "pending"
        if numeric_class is None:
            explanation.append(f"Asset value incomplete (range {lo}-{hi}); unknown inputs can change the category.")
        if any(o["triggered"] is None for o in overrides):
            explanation.append("Crown Jewel override inputs unknown: " +
                               ", ".join(o["label"] for o in overrides if o["triggered"] is None) + ".")
        if numeric_class:
            explanation.append(f"Numeric class would be {numeric_class}.")
    return {"params": params, "asset_value": asset_value, "asset_range": [lo, hi], "complete": complete,
            "numeric_class": numeric_class, "overrides": overrides, "criticality": criticality,
            "criticality_status": status, "explanation": " ".join(explanation), "ruleset": RULESET_VERSION}


# ---------------------------------------------------------------------------
# Control applicability + deterministic validation
# ---------------------------------------------------------------------------
WEAK_CRYPTO = re.compile(r"\b(des(?!\w)|des-?56|3des|triple[- ]?des|rc4|md5|sha-?1\b|ssl ?v?[23]|tls ?v?1\.[01]\b|clear ?text|plain ?text|base64)",
                         re.I)
STRONG_HASH = re.compile(r"\b(bcrypt|scrypt|argon2|pbkdf2)\b", re.I)


def context(state, valuation):
    acc = eff_enum(state, "APP_ACCESS", ["Internal", "Internet Facing"])
    intended = eff(state, "APP_INTENDED_USERS") or []
    if isinstance(intended, str):
        intended = [intended]
    customer_facing = None
    if intended:
        customer_facing = any("public" in str(x).lower() or "customer" in str(x).lower() for x in intended)
    elif acc == "Internet Facing":
        customer_facing = None
    conf = eff_enum(state, "APP_CONFIDENTIALITY", ["Strictly Confidential", "Confidential", "Internal Use", "Public"])
    pci, card_flags = pci_status(state)
    build = str(eff(state, "APP_BUILD") or "").lower()
    crit = valuation.get("criticality")
    return {
        "criticality": crit,
        "crown_jewel": None if crit is None else crit == "Crown Jewel",
        "internet_facing": None if acc is None else acc == "Internet Facing",
        "internal": None if acc is None else acc == "Internal",
        "customer_facing": customer_facing,
        "ad": eff_enum(state, "SUP_AD_INTEGRATED", ["Yes", "No", "Hybrid"]),
        "confidential": None if conf is None else conf in ("Confidential", "Strictly Confidential"),
        "pci": None if pci is None else pci == "PCI",
        "stores_card": card_flags.get("stores") if card_flags else None,
        "stores_passwords": eff_enum(state, "SUP_STORES_PASSWORDS", ["Yes", "No"]),
        "stores_otp": eff_enum(state, "SUP_STORES_OTP", ["Yes", "No"]),
        "sensitive_transit": eff_enum(state, "SUP_SENSITIVE_TRANSIT", ["Yes", "No"]),
        "cots": True if ("cots" in build or "vendor" in build) else (False if build else None),
    }


def _or(*vals):
    if any(v is True for v in vals):
        return True
    if all(v is False for v in vals):
        return False
    return None


def _res(applicable, app_reason, rule, basis, validation=None, reason="", route=None):
    return {"applicability": {True: "applicable", False: "not_applicable", None: "pending"}[applicable],
            "applicability_reason": app_reason, "rule_id": rule, "basis": basis,
            "validation": validation if applicable is not False else "NA",
            "validation_reason": reason if applicable is not False else "Not applicable: " + app_reason,
            "route": route}


def _yes_good(av, positive="Compliant"):
    if av is None or av.get("yn") is None:
        return "pending", "No supported answer; evidence pending."
    if av["yn"] == "Yes":
        return positive, "Reported implemented; evidence sufficiency subject to analyst review."
    return "Non-Compliant", "Reported not implemented."


def _crypto(av, kind):
    if av is None:
        return "pending", "No supported answer.", None
    prot = av.get("protected_yn")
    blob = " ".join(str(av.get(k) or "") for k in ("method", "algorithm", "key_length", "detail"))
    if prot == "No":
        return "Non-Compliant", "Reported not encrypted/protected.", None
    if prot is None:
        return "pending", "Protection status not stated.", None
    if WEAK_CRYPTO.search(blob):
        return "Non-Compliant", f"Obsolete/weak mechanism reported ({WEAK_CRYPTO.search(blob).group(0)}) - provisional gap (P).", None
    if kind == "password":
        if STRONG_HASH.search(blob):
            return "Compliant", "Adaptive password hashing reported (P: password-storage guidance).", None
        return "pending", "Password protection reported but mechanism needs assessment (hashing vs reversible encryption).", "llm3"
    if not (av.get("algorithm") or av.get("key_length")):
        return "pending", "Encryption reported without algorithm/key length evidence.", "analyst"
    return "pending", "Encryption reported; usage, mode, key management and production evidence need assessment (AES-256 alone is not proof).", "llm3"


def evaluate_control(cid, state, ctx):
    av = control_value(state, cid)
    ad = ctx["ad"]
    non_ad = None if ad is None else ad in ("No", "Hybrid")
    if cid == "AC01":
        r = _res(ctx["internal"], "Internal applications only (D).", "AC01-R1", "D")
        if r["applicability"] == "applicable":
            r["validation"], r["validation_reason"] = _yes_good(av)
        return r
    if cid == "AC02":
        app = _or(ctx["customer_facing"], ctx["internet_facing"] and ctx["pci"], ctx["internet_facing"] and ctx["customer_facing"])
        r = _res(app, "Electronic banking / customer-facing systems (D).", "AC02-R1", "D")
        if r["applicability"] == "applicable":
            r["validation"], r["validation_reason"] = _yes_good(av)
            if r["validation"] == "Compliant":
                r["validation"], r["route"] = "pending", "analyst"
                r["validation_reason"] = "MFA reported; confirm actual factors (OTP/token + password) before Compliant."
        return r
    if cid in ("AC03", "AC04", "AC05"):
        reason = "Applications not integrated with AD (D); hybrid local accounts reviewed."
        r = _res(non_ad, reason, f"{cid}-R1", "D")
        if r["applicability"] != "applicable":
            return r
        if av is None:
            r["validation"], r["validation_reason"] = "pending", "No supported answer."
        elif cid == "AC03":
            reg, adm = av.get("regular_days"), av.get("admin_days")
            enforced = to_yesno(av.get("enforced"))
            if enforced == "No":
                r["validation"], r["validation_reason"] = "Non-Compliant", "Password expiry not enforced."
            elif reg is None and adm is None:
                r["validation"], r["validation_reason"] = "pending", "Maximum password age not reported."
            elif (reg is not None and reg > 60) or (adm is not None and adm > 30):
                r["validation"], r["validation_reason"] = "Non-Compliant", f"Reported regular={reg} / admin={adm} days exceeds 60/30."
            elif reg is not None and adm is not None:
                r["validation"], r["validation_reason"] = "Compliant", f"Regular={reg} <= 60 and admin={adm} <= 30 (shorter accepted provisionally)."
            else:
                r["validation"], r["validation_reason"] = "pending", "Only one of regular/admin periods reported."
        else:
            limit = 14 if cid == "AC04" else 90
            days, yn = av.get("days"), av.get("yn")
            if yn == "No":
                r["validation"], r["validation_reason"] = "Non-Compliant", "Automatic disabling not configured."
            elif days is not None:
                ok = days <= limit
                r["validation"] = "Compliant" if ok else "Non-Compliant"
                r["validation_reason"] = f"Configured threshold {days} days vs required {limit}."
            elif yn == "Yes":
                r["validation"], r["validation_reason"], r["route"] = "pending", "Reported yes; threshold configuration not evidenced.", "analyst"
            else:
                r["validation"], r["validation_reason"] = "pending", "No supported answer."
        return r
    if cid in ("AC06", "AC07", "PD01", "PD03"):
        r = _res(True, "Generally applicable (P).", f"{cid}-R1", "P")
        r["validation"], r["validation_reason"] = _yes_good(av)
        return r
    if cid == "AC08":
        r = _res(True, "Informational question; no required number is stated.", "AC08-R1", "D")
        r["validation"], r["validation_reason"] = "NA", "Informational - count extracted, compliance not forced."
        return r
    if cid == "AC09":
        r = _res(True, "Required where separation of duties is necessary for sensitive approval activities (P).", "AC09-R1", "P")
        if av is None or av.get("yn") is None:
            r["validation"], r["validation_reason"] = "pending", "No supported answer."
        elif av["yn"] == "Yes":
            r["validation"], r["validation_reason"] = "Compliant", "Maker-checker reported for processes."
        else:
            r["validation"], r["validation_reason"], r["route"] = "pending", "No maker-checker; requires assessment of which processes need it.", "llm3"
        return r
    if cid in ("CR01", "CR02"):
        app = ctx["confidential"]
        if cid == "CR01" and ctx["sensitive_transit"] == "No":
            app = False
        r = _res(app, "Confidential/Strictly Confidential data transmitted/stored (D).", f"{cid}-R1", "D")
        if r["applicability"] == "applicable":
            r["validation"], r["validation_reason"], r["route"] = _crypto(av, "data")
        return r
    if cid == "CR03":
        app = None if ctx["stores_passwords"] is None else ctx["stores_passwords"] == "Yes"
        if app is None and av and av.get("applicable_yn"):
            app = av["applicable_yn"] == "Yes"
        r = _res(app, "Application stores user passwords (D).", "CR03-R1", "D")
        if r["applicability"] == "applicable":
            r["validation"], r["validation_reason"], r["route"] = _crypto(av, "password")
        return r
    if cid == "CR04":
        app = None if ctx["stores_otp"] is None else ctx["stores_otp"] == "Yes"
        if app is None and av and av.get("applicable_yn"):
            app = av["applicable_yn"] == "Yes"
        r = _res(app, "OTP stored in database (D).", "CR04-R1", "D")
        if r["applicability"] == "applicable":
            r["validation"], r["validation_reason"], r["route"] = _crypto(av, "otp")
        return r
    if cid == "CR05":
        sc = ctx["stores_card"]
        app = None if sc is None else sc == "Yes"
        if app is None and av and av.get("applicable_yn"):
            app = av["applicable_yn"] == "Yes"
        r = _res(app, "Card data stored (D); PCI status alone does not prove storage.", "CR05-R1", "D")
        if r["applicability"] == "applicable":
            r["validation"], r["validation_reason"], r["route"] = _crypto(av, "card")
        return r
    if cid == "INF01":
        r = _res(_or(ctx["crown_jewel"], ctx["internet_facing"]), "Crown Jewel OR Internet Facing (P interpretation of D).", "INF01-R1", "P")
        if r["applicability"] == "applicable":
            r["validation"], r["validation_reason"] = _yes_good(av)
        return r
    if cid == "INF02":
        r = _res(True, "Generally applicable (P).", "INF02-R1", "P")
        if av is None or av.get("yn") is None:
            r["validation"], r["validation_reason"] = "pending", "No supported answer."
        elif av["yn"] == "No":
            r["validation"], r["validation_reason"] = "Compliant", "No insecure protocols reported between components."
        else:
            r["validation"], r["validation_reason"] = "Non-Compliant", "Insecure protocol(s) reported between components."
        return r
    if cid == "INF03":
        r = _res(ctx["customer_facing"], "Customer-facing applications (D).", "INF03-R1", "D")
        if r["applicability"] == "applicable":
            r["validation"], r["validation_reason"] = _yes_good(av)
        return r
    if cid == "INF04":
        r = _res(True, "Shared folder use reviewed for sensitive data exposure (P); existence alone is not a gap.", "INF04-R1", "P")
        if av is None or av.get("yn") is None:
            r["validation"], r["validation_reason"] = "pending", "No supported answer."
        elif av["yn"] == "No":
            r["validation"], r["validation_reason"] = "Compliant", "No shared folders used."
        else:
            r["validation"], r["validation_reason"], r["route"] = "pending", "Shared folders used; review data classification and access controls.", "llm3"
        return r
    if cid == "INF05":
        r = _res(ctx["pci"], "PCI applications (D).", "INF05-R1", "D")
        if r["applicability"] == "applicable":
            r["validation"], r["validation_reason"] = _yes_good(av)
        return r
    if cid == "SC01":
        r = _res(True, "Source code certification or applicable COTS vendor assurance (template example; analyst review).", "SC01-R1", "P")
        if av is None or av.get("yn") is None:
            r["validation"], r["validation_reason"] = "pending", "Certificate/review report not evidenced (missing certificate is not proof review never happened)."
        elif av["yn"] == "Yes":
            r["validation"], r["validation_reason"] = "Compliant", "Certification reported; verify certificate/report."
        elif ctx["cots"]:
            r["validation"], r["validation_reason"], r["route"] = "pending", "COTS product: assess vendor assurance in lieu of CISD certification.", "llm3"
        else:
            r["validation"], r["validation_reason"] = "Non-Compliant", "Source code not certified by CISD."
        return r
    if cid == "LM01":
        r = _res(_or(ctx["crown_jewel"], ctx["internet_facing"]), "Crown Jewel OR Internet Facing (P interpretation).", "LM01-R1", "P")
        if r["applicability"] == "applicable":
            r["validation"], r["validation_reason"] = _yes_good(av)
        return r
    if cid == "LM02":
        r = _res(ctx["crown_jewel"], "Crown Jewel applications (D).", "LM02-R1", "D")
        if r["applicability"] == "applicable":
            r["validation"], r["validation_reason"] = _yes_good(av)
        return r
    if cid == "PD02":
        r = _res(True, "Technical accounts assessed against least privilege (P), not account count.", "PD02-R1", "P")
        if av is None:
            r["validation"], r["validation_reason"] = "pending", "Technical accounts not listed."
        else:
            r["validation"], r["validation_reason"], r["route"] = "pending", "Accounts listed; appropriateness requires assessment.", "llm3"
        return r
    return _res(None, "No rule configured.", f"{cid}-NONE", "I")


def evaluate_controls(state, valuation):
    ctx = context(state, valuation)
    out = {}
    overrides = state.get("control_overrides", {})
    proposals = state.get("control_llm", {})
    for c in CONTROLS:
        cid = c["id"]
        r = evaluate_control(cid, state, ctx)
        r["control_id"] = cid
        r["source"] = "rule"
        if r["validation"] == "pending" and r.get("route") == "llm3" and cid in proposals:
            p = proposals[cid]
            if p.get("proposed_validation") in ("Compliant", "Non-Compliant", "NA"):
                r["validation"] = p["proposed_validation"]
                r["validation_reason"] = "LLM 3 proposal (pending analyst confirmation): " + (p.get("reason") or "")
                r["source"] = "llm3_proposal"
        if cid in overrides:
            o = overrides[cid]
            r["rule_validation"] = r["validation"]
            r["validation"] = o["validation"]
            r["validation_reason"] = f"Analyst decision: {o.get('reason', '')}"
            r["source"] = "analyst"
        out[cid] = r
    return out, ctx


def answer_display(state, cid):
    """Human readable answer used for the Word 'Answer' column."""
    a = state.get("answers", {}).get(cid)
    av = control_value(state, cid)
    if av is None:
        if a and a.get("status") == "conflict":
            return "Conflicting evidence - pending review"
        return None
    c = next(x for x in CONTROLS if x["id"] == cid)
    det = av.get("detail")
    if c["type"] == "periods":
        parts = []
        if av.get("regular_days") is not None:
            parts.append(f"Regular users: {av['regular_days']} days")
        if av.get("admin_days") is not None:
            parts.append(f"Admins: {av['admin_days']} days")
        if to_yesno(av.get("enforced")) == "No":
            parts.insert(0, "Not enforced")
        s = "; ".join(parts) or str(av.get("enforced") or "")
    elif c["type"] == "crypto":
        prot = av.get("protected_yn")
        bits = [x for x in (av.get("method"), av.get("algorithm"), av.get("key_length")) if x]
        if av.get("applicable_yn") == "No":
            s = "Not applicable (data not present/stored)"
        else:
            s = (prot or "") + (" - " + ", ".join(bits) if bits else "")
    elif c["type"] == "days":
        s = (av.get("yn") or "") + (f" ({av['days']} days)" if av.get("days") is not None else "")
    else:
        v = av.get("value")
        s = str(v) if v is not None else ""
    if det and det not in s:
        s = f"{s} - {det}" if s else det
    return s.strip(" -") or None
